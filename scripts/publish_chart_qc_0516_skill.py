#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0516_v1"
REPORT_PATH = ROOT / "tasks" / "chart-qc-0516-publish-2026-05-16.json"

SOURCE_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
TARGET_SKILL_CODE = "chart_qc_0516"
TARGET_SKILL_NAME = "病历质控0516"
TARGET_PACKAGE_ID = "canonical-chart-qc-0516-package"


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


def _now_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def _fetch_one(conn: Any, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def _fetch_source_baseline(conn: Any) -> dict[str, Any]:
    skill = _fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, status, capability_type, skill_scope, execution_profile
          FROM skills
         WHERE skill_id = %s
        """,
        (SOURCE_SKILL_ID,),
    )
    version = _fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, runtime_adapter, runtime_mode,
               is_published, package_id
          FROM skill_versions
         WHERE skill_id = %s AND is_published = 1
         ORDER BY created_at DESC, skill_version_id DESC
         LIMIT 1
        """,
        (SOURCE_SKILL_ID,),
    )
    return {"skill": skill, "published_version": version}


def _validate_package() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from app.services.portable_method_package_contract import validate_portable_package_files

    files = _package_files()
    issues = [issue.to_payload() for issue in validate_portable_package_files(files)]
    manifest = _json_load_file("skill.pkg.json")
    if str(manifest.get("source_skill", {}).get("skill_name") or "") != TARGET_SKILL_NAME:
        issues.append({"code": "target_skill_name_mismatch", "message": "package source_skill.skill_name mismatch"})
    if str(manifest.get("method", {}).get("runtime_adapter") or "") != "clinical_case":
        issues.append({"code": "runtime_adapter_mismatch", "message": "package runtime_adapter must be clinical_case"})
    if str(manifest.get("method", {}).get("product_id") or "") != "chart_qc_case_review":
        issues.append({"code": "product_id_mismatch", "message": "package product_id must be chart_qc_case_review"})
    return manifest, issues


def _ensure_package_row(conn: Any, manifest: dict[str, Any], validation_issues: list[dict[str, Any]]) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso

    checksums = _json_load_file("checksums.json")
    file_manifest = checksums.get("files") if isinstance(checksums, dict) else []
    row = _fetch_one(
        conn,
        """
        SELECT package_id, bundle_root_path, import_status, compatibility_status,
               materialized_skill_id, materialized_version_id
          FROM skill_packages
         WHERE package_id = %s
        """,
        (TARGET_PACKAGE_ID,),
    )
    compatibility_status = "compatible" if not validation_issues else "incompatible"
    compatibility_report = {
        "portable_package": {
            "schema_version": manifest.get("schema_version"),
            "status": compatibility_status,
            "issues": validation_issues,
        }
    }
    params = (
        "system",
        "repo_canonical_method_package",
        "chart_qc_case_review",
        "chart_platform/method_packages/chart_qc_0516_v1",
        "clinical_method_bundle",
        str(PACKAGE_ROOT),
        dumps_json(manifest),
        dumps_json(file_manifest or []),
        compatibility_status,
        dumps_json(compatibility_report),
        "staged",
        utc_now_iso(),
        TARGET_PACKAGE_ID,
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
                "chart-qc-0516-publish-script",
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
                "updated_by": "chart-qc-0516-publish-script",
                "visibility_scope": "system",
            },
        )
        action = "inserted"
    row = _fetch_one(
        conn,
        "SELECT skill_id, skill_name, skill_code, status, capability_type, skill_scope, execution_profile FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    return {"action": action, **(row or {"skill_id": skill_id})}


def _copy_reference_kb_bindings(conn: Any, *, target_skill_id: str) -> dict[str, Any]:
    from app.core.database import execute, utc_now_iso

    source_rows = conn.execute(
        """
        SELECT binding_id, doc_id, binding_scope, enabled, priority, binding_role
          FROM skill_kb_bindings
         WHERE skill_id = %s
           AND enabled IS TRUE
           AND (binding_role IS NULL OR binding_role = 'reference')
         ORDER BY priority DESC, doc_id
        """,
        (SOURCE_SKILL_ID,),
    ).fetchall()
    copied = 0
    updated = 0
    existing = 0
    doc_ids: list[str] = []
    for raw_row in source_rows:
        row = dict(raw_row)
        doc_id = str(row.get("doc_id") or "")
        if not doc_id:
            continue
        doc_ids.append(doc_id)
        current = _fetch_one(
            conn,
            """
            SELECT binding_id, binding_scope, enabled, priority, binding_role
              FROM skill_kb_bindings
             WHERE skill_id = %s AND doc_id = %s
            """,
            (target_skill_id, doc_id),
        )
        params = (
            str(row.get("binding_scope") or "specific_skill"),
            bool(row.get("enabled") is not False),
            int(row.get("priority") or 0),
            row.get("binding_role") or "reference",
        )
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

    bound_docs = conn.execute(
        """
        SELECT skb.doc_id, kd.doc_title, kd.visibility_scope, kd.is_searchable, skb.priority, skb.binding_role
          FROM skill_kb_bindings skb
          LEFT JOIN kb_documents kd ON kd.doc_id = skb.doc_id
         WHERE skb.skill_id = %s
           AND skb.enabled IS TRUE
           AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
         ORDER BY skb.priority DESC, skb.doc_id
        """,
        (target_skill_id,),
    ).fetchall()
    readable_docs = [
        dict(row)
        for row in bound_docs
        if dict(row).get("is_searchable") is True
    ]
    return {
        "source_skill_id": SOURCE_SKILL_ID,
        "target_skill_id": target_skill_id,
        "source_reference_binding_count": len(source_rows),
        "target_reference_binding_count": len(bound_docs),
        "copied_count": copied,
        "updated_count": updated,
        "already_matching_count": existing,
        "source_doc_ids": doc_ids,
        "target_docs": [dict(row) for row in bound_docs],
        "readable_reference_doc_count": len(readable_docs),
    }


def _version_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    package_hash = str(manifest.get("package_hash") or "").strip()
    runtime_bundle = _json_load_file("compiled/runtime_bundle.json")
    authoring_bundle = _json_load_file("compiled/authoring_bundle.json")
    launch_contract = _json_load_file("compiled/launch_contract.json")
    reasoning_schema = _json_load_file("source/reasoning_schema.json")
    compiled_dsl = _json_load_file("compiled/compiled_dsl.json")
    authoring_meta = _json_load_file("source/authoring_meta.json")
    authoring_meta["materialized_skill_name"] = TARGET_SKILL_NAME
    authoring_meta["materialized_package_id"] = TARGET_PACKAGE_ID
    return {
        "version_label": f"0516-package-formal-qc-{_now_label()}",
        "clinical_intent": str(runtime_bundle.get("clinical_intent") or ""),
        "logic_notes": str(runtime_bundle.get("logic_notes") or ""),
        "runtime_adapter": "clinical_case",
        "runtime_mode": "default",
        "package_id": TARGET_PACKAGE_ID,
        "reasoning_schema": reasoning_schema,
        "compiled_dsl": compiled_dsl,
        "validation_result": "ok",
        "validation_messages": ["package_materialized_chart_qc_0516"],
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
        "method_version": "chart-qc-0516-package-formal-qc/v1.0.0",
        "method_compile_hash": package_hash,
    }


def _ensure_version(conn: Any, *, skill_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso
    from app.services.skill_package_service import update_skill_package_materialization
    from app.services.skill_service import create_skill_version

    package_hash = str(manifest.get("package_hash") or "").strip()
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
        (skill_id, TARGET_PACKAGE_ID, package_hash),
    )
    action = "existing"
    if existing:
        version_id = existing["skill_version_id"]
    else:
        version_id = create_skill_version(conn, skill_id, _version_payload(manifest))
        action = "inserted"

    release_note = (
        "Chart-QC 0516 package-backed materialization from canonical-chart-qc-0516-package; "
        "formal deterministic subset is marker/hint based and max_parallel remains 2."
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
            dumps_json({"package_hash": package_hash, "status": "compatible"}),
            package_hash,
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
    skill = _fetch_one(
        conn,
        "SELECT capability_type, skill_scope, execution_profile, status FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    version = _fetch_one(
        conn,
        "SELECT package_id, runtime_adapter, runtime_mode, is_published, method_compile_hash FROM skill_versions WHERE skill_version_id = %s",
        (version_id,),
    )
    package = _fetch_one(
        conn,
        "SELECT package_id, bundle_root_path, import_status, materialized_skill_id, materialized_version_id FROM skill_packages WHERE package_id = %s",
        (TARGET_PACKAGE_ID,),
    )
    kb_bindings = conn.execute(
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
    ).fetchall()
    source_after = _fetch_source_baseline(conn)
    return {
        "skill_row": skill,
        "published_version_row": version,
        "package_row": package,
        "reference_kb_bindings": [dict(row) for row in kb_bindings],
        "source_0514_after": source_after,
    }


def build_or_publish(*, dsn: str, execute: bool, output: Path) -> dict[str, Any]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        source_before = _fetch_source_baseline(conn)
        manifest, validation_issues = _validate_package()
        report: dict[str, Any] = {
            "schema_version": "chart-qc-0516-publish/v1",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "execute": execute,
            "package": {
                "package_id": TARGET_PACKAGE_ID,
                "package_hash": manifest.get("package_hash"),
                "validation_issues": validation_issues,
            },
            "source_0514_before": source_before,
        }
        if validation_issues:
            report["verdict"] = {"status": "fail", "blocking": ["package_validation"]}
            output.write_bytes(_json_bytes(report))
            return report
        if not execute:
            report["planned"] = {
                "skill_name": TARGET_SKILL_NAME,
                "skill_code": TARGET_SKILL_CODE,
                "package_id": TARGET_PACKAGE_ID,
            }
            report["verdict"] = {"status": "dry_run", "blocking": []}
            output.write_bytes(_json_bytes(report))
            return report

        package_row = _ensure_package_row(conn, manifest, validation_issues)
        skill = _ensure_skill(conn)
        kb_bindings = _copy_reference_kb_bindings(conn, target_skill_id=str(skill["skill_id"]))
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
        conn.commit()
        blockers: list[str] = []
        skill_row = verification.get("skill_row") or {}
        version_row = verification.get("published_version_row") or {}
        package_verify = verification.get("package_row") or {}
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
        if int(kb_bindings.get("target_reference_binding_count") or 0) <= 0:
            blockers.append("reference_kb_bindings")
        if int(kb_bindings.get("readable_reference_doc_count") or 0) <= 0:
            blockers.append("readable_reference_kb_docs")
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
                "verdict": {"status": "pass" if not blockers else "fail", "blocking": blockers},
            }
        )
        output.write_bytes(_json_bytes(report))
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Create and publish package-backed 病历质控0516 in the local DB.")
    parser.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    parser.add_argument("--execute", action="store_true", help="Mutate the local DB. Omit for dry-run report only.")
    parser.add_argument("--output", default=str(REPORT_PATH))
    args = parser.parse_args()
    report = build_or_publish(dsn=args.dsn, execute=args.execute, output=Path(args.output))
    print(json.dumps({
        "status": report["verdict"]["status"],
        "blocking": report["verdict"]["blocking"],
        "execute": report.get("execute"),
        "skill_id": (report.get("skill") or {}).get("skill_id"),
        "skill_version_id": (report.get("version") or {}).get("skill_version_id"),
        "external_readiness": (report.get("external_readiness") or {}).get("status"),
        "report_path": str(args.output),
    }, ensure_ascii=False, indent=2))
    return 0 if report["verdict"]["status"] in {"pass", "dry_run"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
