#!/usr/bin/env python3
"""Isolated acceptance drill for content-release backup/restore/re-anchor.

This helper is deliberately tied to the disposable content-validation-v4
environment.  It never targets the developer database for destructive work;
the actual database replacement remains an explicit host-side command between
``degrade`` and ``reconcile``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

BUILD_SHA = "66c1c3e58182209582072f8a0cbf0e6c3df0e7c5"
TARGET_ENVIRONMENT = "content-validation-v4"
TARGET_DATABASE = "pharmacy_review_content_v4"
TARGET_PG_PORT = 55432
TARGET_REDIS_PORT = 56379
TARGET_QDRANT_PORT = 56333
DOCKER_SOCKET = "/Users/ryan/.colima/yxdp2-content-validation/docker.sock"
POSTGRES_CONTAINER = "yxdp2-content-pg"
SOURCE_DSN = "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review"

BASELINE_RECEIPT = Path(
    "/tmp/yxdp2-content-validation-v4.yhtYbM/target-assets/content-deployments/"
    "911795fb-3053-4b9f-8177-817145829e51/target-state-receipt.json"
)
CURRENT_RECEIPT = Path(
    "/tmp/yxdp2-content-validation-v4.yhtYbM/target-assets/content-deployments/"
    "8d86c3a5-718b-48d1-a96d-5e0b8ad4f43a/target-state-receipt.json"
)

PILOT_SELECTIONS = [
    {
        "family": "clinical_method_bundle",
        "skill_id": "328845fe-826a-41d2-a714-438780e72ee9",
        "skill_version_id": "8356bec4-6009-4984-b61b-97f42f98fe87",
        "required": True,
    },
    {
        "family": "general_workflow_v2",
        "skill_id": "b5cc56d1-5837-4125-a31f-4c5cbf4f146b",
        "skill_version_id": "422a79fc-fa3a-4393-90e6-7ee181d1de8d",
        "required": True,
    },
    {
        "family": "uploaded_knowledge",
        "doc_id": "4c05a6e5-00e3-4a43-aa6a-e7aaff8acd06",
        "required": True,
    },
    {
        "family": "distilled_knowledge",
        "document_id": "doc_f0fbed99b708f90681006c7df1ae5a2d",
        "version_id": "version_538fe3d3dd8973a059b0994b523ecf0f",
        "required": True,
    },
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def _digest_json(value: object) -> str:
    return _digest_bytes(_canonical(value))


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def _read_json(path: Path) -> dict:
    value = json.loads(path.resolve(strict=True).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"expected JSON object: {path}")
    return value


def _postgres_password() -> str:
    output = subprocess.check_output(
        [
            "docker",
            "-H",
            f"unix://{DOCKER_SOCKET}",
            "inspect",
            "-f",
            "{{range .Config.Env}}{{println .}}{{end}}",
            POSTGRES_CONTAINER,
        ],
        text=True,
    )
    for line in output.splitlines():
        if line.startswith("POSTGRES_PASSWORD="):
            return line.split("=", 1)[1]
    raise RuntimeError("isolated PostgreSQL password not found")


def _target_dsn() -> str:
    password = urllib.parse.quote(_postgres_password(), safe="")
    return (
        f"postgresql://postgres:{password}@127.0.0.1:{TARGET_PG_PORT}/"
        f"{TARGET_DATABASE}"
    )


def _configure_source(output: Path) -> None:
    os.environ.update(
        {
            "PG_DSN": SOURCE_DSN,
            "CONTENT_ENVIRONMENT_KEY": "local-dev",
            "YXDP2_GIT_COMMIT": BUILD_SHA,
            # Source file rows use storage-relative keys; resolve them against
            # the canonical local source storage while keeping generated
            # release artifacts isolated under the drill output directory.
            "STORAGE_ROOT": "/Users/ryan/.yxdp2/storage",
            "SKILL_ASSET_REPO_ROOT": str(output / "source-assets"),
        }
    )
    from app.core.config import get_settings

    get_settings.cache_clear()


def _configure_target(output: Path) -> str:
    dsn = _target_dsn()
    os.environ.update(
        {
            "PG_DSN": dsn,
            "REDIS_URL": f"redis://127.0.0.1:{TARGET_REDIS_PORT}/0",
            "QDRANT_URL": f"http://127.0.0.1:{TARGET_QDRANT_PORT}",
            "CONTENT_ENVIRONMENT_KEY": TARGET_ENVIRONMENT,
            "YXDP2_GIT_COMMIT": BUILD_SHA,
            "STORAGE_ROOT": "/tmp/yxdp2-content-validation-v4.yhtYbM/target-storage",
            "SKILL_ASSET_REPO_ROOT": "/tmp/yxdp2-content-validation-v4.yhtYbM/target-assets",
            "LLM_MOCK_MODE": "true",
        }
    )
    from app.core.config import get_settings

    get_settings.cache_clear()
    return dsn


def _connect(dsn: str):
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(dsn, row_factory=dict_row)


def _insert_export_history(conn, receipts: list[dict]) -> None:
    from app.core.database import dumps_json, utc_now_iso

    now = utc_now_iso()
    for receipt in receipts:
        conn.execute(
            """INSERT INTO skill_asset_exports(
                 export_id,export_type,source_env,target_env,status,git_commit_sha,
                 manifest_path,strict,items_json,result_json,target_environment_key,
                 desired_state_hash,manifest_hash,package_hash,is_receipt_head,
                 row_version,created_by,created_at,updated_at
               ) VALUES(%s,'content_release_v1','local-dev',%s,'exported',%s,
                        '',TRUE,'[]',%s,%s,%s,%s,%s,FALSE,1,'validation-admin',%s,%s)""",
            (
                receipt["release_id"],
                receipt["target_environment_key"],
                BUILD_SHA,
                dumps_json({"target_schema_capabilities": ["content_release_v1"]}),
                receipt["target_environment_key"],
                receipt["desired_state_hash"],
                receipt["manifest_hash"],
                receipt["package_hash"],
                now,
                now,
            ),
        )


def _create_source_package(output: Path, receipts: list[dict], *, label: str) -> dict:
    _configure_source(output)
    from app.services.content_release_service import (
        content_release_checksum_path,
        content_release_download_path,
        create_content_release,
        export_content_release,
        import_content_target_receipt,
        preflight_content_release,
    )

    conn = _connect(SOURCE_DSN)
    try:
        _insert_export_history(conn, receipts[:-1] if receipts[-1].get("receipt_kind") == "restored" else receipts)
        for receipt in receipts:
            accepted = import_content_target_receipt(
                conn,
                receipt=receipt,
                imported_by="validation-admin",
            )
            if not accepted.get("accepted"):
                raise RuntimeError("target receipt was not accepted")
        release = create_content_release(
            conn,
            source_environment_key="local-dev",
            target_environment_key=TARGET_ENVIRONMENT,
            target_git_commit_sha=BUILD_SHA,
            target_schema_capabilities=["content_release_v1"],
            selections=PILOT_SELECTIONS,
            created_by="validation-admin",
            idempotency_key=f"{label}-{uuid.uuid4()}",
        )
        release = preflight_content_release(conn, release["release_id"])
        if release.get("status") != "preflight_passed" or release.get("blockers"):
            raise RuntimeError(f"source preflight failed: {release}")
        release = export_content_release(conn, release["release_id"])
        archive = content_release_download_path(conn, release["release_id"])
        checksum = content_release_checksum_path(conn, release["release_id"])
        copied_archive = output / archive.name
        copied_checksum = output / checksum.name
        shutil.copy2(archive, copied_archive)
        shutil.copy2(checksum, copied_checksum)
        with zipfile.ZipFile(copied_archive, "r") as package:
            exported_manifest = json.loads(package.read("manifest.json"))
        return {
            "release": release,
            "archive": str(copied_archive),
            "checksum": str(copied_checksum),
            "based_on": exported_manifest.get("based_on"),
        }
    finally:
        conn.rollback()
        conn.close()


def command_source_package(args: argparse.Namespace) -> None:
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    receipts = [_read_json(BASELINE_RECEIPT), _read_json(CURRENT_RECEIPT)]
    result = _create_source_package(output, receipts, label="recovery-drill-degraded-release")
    _write_json(output / "source-package-result.json", result)
    print(json.dumps(result, ensure_ascii=False))


def _target_current(conn) -> tuple[dict, dict]:
    row = conn.execute(
        """SELECT * FROM skill_asset_imports
           WHERE target_environment_key=%s AND is_current IS TRUE""",
        (TARGET_ENVIRONMENT,),
    ).fetchone()
    if not row:
        raise RuntimeError("isolated target has no current content state")
    result = json.loads(row.get("result_json") or "{}")
    receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else None
    if not receipt:
        raise RuntimeError("isolated target current receipt is missing")
    return dict(row), receipt


def _backup_evidence(output: Path, dump_path: Path, current: dict, receipt: dict) -> tuple[Path, dict]:
    backup_dir = output / f"backup-content-v4-{uuid.uuid4().hex[:12]}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    copied_dump = backup_dir / "postgres.dump"
    shutil.copy2(dump_path.resolve(strict=True), copied_dump)
    manifest = {
        "created_at": _now(),
        "git_sha": BUILD_SHA,
        "git_branch": "main",
        "db_only": True,
        "image_tag": "isolated-content-recovery-drill",
        "qdrant_skipped_reason": "unchanged content hashes; no vector mutation in this increment",
        "files": {
            "postgres": copied_dump.name,
            "qdrant": None,
            "redis": None,
            "storage": None,
        },
        "postgres_sha256": _digest_bytes(copied_dump.read_bytes()),
    }
    manifest_path = backup_dir / "manifest.json"
    _write_json(manifest_path, manifest)
    backup_receipt = {
        "schema_version": "yxdp2_content_backup_receipt/v1",
        "status": "verified",
        "backup_id": backup_dir.name,
        "target_environment_key": TARGET_ENVIRONMENT,
        "manifest_hash": _digest_bytes(manifest_path.read_bytes()),
        "current_release_id": current["release_id"],
        "current_desired_state_hash": current["desired_state_hash"],
        "current_receipt_id": receipt["receipt_id"],
        "current_receipt_hash": receipt["receipt_hash"],
        "created_at": _now(),
    }
    backup_receipt["receipt_hash"] = _digest_json(backup_receipt)
    _write_json(backup_dir / "backup-receipt.json", backup_receipt)
    return backup_dir, backup_receipt


def command_degrade(args: argparse.Namespace) -> None:
    output = Path(args.output).resolve()
    package = Path(args.package).resolve(strict=True)
    dump_path = Path(args.dump).resolve(strict=True)
    dsn = _configure_target(output)
    from app.services import content_deployment_service as deployment_service

    conn = _connect(dsn)
    try:
        current, current_receipt = _target_current(conn)
        backup_dir, backup_receipt = _backup_evidence(
            output,
            dump_path,
            current,
            current_receipt,
        )
        deployment = deployment_service.create_content_deployment_from_archive(
            conn,
            incoming_path=package,
            created_by="validation-admin",
            idempotency_key=f"recovery-drill-{uuid.uuid4()}",
        )
        deployment = deployment_service.preflight_content_deployment(
            conn,
            deployment["deployment_id"],
            backup_receipt=backup_receipt,
        )
        conn.commit()
        if deployment.get("status") != "preflight_passed":
            raise RuntimeError(f"target preflight failed: {deployment}")
        deployment = deployment_service.install_content_deployment(
            conn,
            deployment["deployment_id"],
            maintenance_confirmed=True,
        )
        deadline = time.monotonic() + 30
        while deployment.get("status") == "indexing" and time.monotonic() < deadline:
            row = conn.execute(
                "SELECT job_generation,job_id FROM skill_asset_imports WHERE import_id=%s",
                (deployment["deployment_id"],),
            ).fetchone()
            deployment = deployment_service.reconcile_content_deployment(
                conn,
                deployment["deployment_id"],
                generation=int(row["job_generation"]),
                owner_token=str(row["job_id"]),
            )
            conn.commit()
            if deployment.get("status") == "indexing":
                time.sleep(1)
        if deployment.get("status") != "validation_required":
            raise RuntimeError(f"target install did not reach validation: {deployment}")

        proof_by_family = {
            "clinical_method_bundle": "d1bff829-43c9-4e4f-85fc-1c30865efd42",
            "general_workflow_v2": "8acf9f8c-7ba7-4700-bdfe-8009ac50ef2e",
        }
        for item in deployment["items"]:
            deployment = deployment_service.validate_content_deployment_asset(
                conn,
                deployment["deployment_id"],
                asset_key=item["asset_key"],
                proof_run_id=proof_by_family.get(item["family"]),
            )
            conn.commit()
            if deployment.get("status") == "validation_failed":
                raise RuntimeError(f"target validation failed: {deployment}")
        if deployment.get("status") != "ready_to_activate":
            raise RuntimeError(f"target validation incomplete: {deployment}")

        failed_smoke = {
            "status": "failed",
            "checked_at": _now(),
            "checks": [
                {"asset_key": item["asset_key"], "passed": False}
                for item in deployment["items"]
            ],
        }
        with patch.object(deployment_service, "_post_activation_smoke", return_value=failed_smoke):
            deployment = deployment_service.activate_content_deployment(
                conn,
                deployment["deployment_id"],
            )
        conn.commit()
        if deployment.get("status") != "activated_degraded":
            raise RuntimeError(f"forced degraded activation did not persist: {deployment}")
        handoff_path = deployment_service.prepare_content_restore_handoff(
            conn,
            deployment["deployment_id"],
        )
        conn.commit()
        handoff = _read_json(handoff_path)
        state = {
            "schema_version": "yxdp2_content_recovery_drill/v1",
            "target_database": TARGET_DATABASE,
            "backup_dir": str(backup_dir),
            "backup_receipt": backup_receipt,
            "handoff": handoff,
            "degraded_deployment_id": deployment["deployment_id"],
            "degraded_release_id": deployment["release_id"],
            "pre_restore_receipt": current_receipt,
            "created_at": _now(),
        }
        _write_json(output / "recovery-drill-state.json", state)
        print(json.dumps(state, ensure_ascii=False))
    finally:
        conn.close()


def command_reconcile(args: argparse.Namespace) -> None:
    output = Path(args.output).resolve()
    state = _read_json(output / "recovery-drill-state.json")
    backup = dict(state["backup_receipt"])
    handoff = dict(state["handoff"])
    dsn = _configure_target(output)
    from app.services.content_deployment_service import reconcile_content_restore_evidence

    restore_result = {
        "schema_version": "yxdp2_restore_result/v1",
        "status": "success",
        "backup_id": backup["backup_id"],
        "target_environment_key": TARGET_ENVIRONMENT,
        "handoff_hash": handoff["handoff_hash"],
        "backup_manifest_hash": backup["manifest_hash"],
        "completed_at": _now(),
    }
    restore_result["restore_result_hash"] = _digest_json(restore_result)
    backup_dir = Path(state["backup_dir"]).resolve(strict=True)
    _write_json(backup_dir / "restore-result.json", restore_result)

    conn = _connect(dsn)
    try:
        restored = reconcile_content_restore_evidence(
            conn,
            target_environment_key=TARGET_ENVIRONMENT,
            handoff=handoff,
            backup_receipt=backup,
            restore_result=restore_result,
        )
        conn.commit()
    finally:
        conn.close()
    receipt = restored.get("receipt") or {}
    if restored.get("status") != "activated" or receipt.get("receipt_kind") != "restored":
        raise RuntimeError(f"restore reconciliation failed: {restored}")

    baseline_receipt = _read_json(BASELINE_RECEIPT)
    current_receipt = dict(state["pre_restore_receipt"])
    next_release = _create_source_package(
        output / "post-restore-source",
        [baseline_receipt, current_receipt, receipt],
        label="recovery-drill-post-restore-release",
    )
    if (next_release.get("based_on") or {}).get("receipt_id") != receipt.get("receipt_id"):
        raise RuntimeError("post-restore source release did not re-anchor to restored receipt")
    report = {
        "schema_version": "yxdp2_content_recovery_drill_report/v1",
        "status": "pass",
        "target_environment_key": TARGET_ENVIRONMENT,
        "restored_release_id": receipt["release_id"],
        "restored_receipt_id": receipt["receipt_id"],
        "restored_receipt_hash": receipt["receipt_hash"],
        "from_receipt_id": receipt["from_receipt_id"],
        "handoff_hash": handoff["handoff_hash"],
        "backup_receipt_hash": backup["receipt_hash"],
        "restore_result_hash": restore_result["restore_result_hash"],
        "post_restore_release_id": next_release["release"]["release_id"],
        "post_restore_based_on": next_release["based_on"],
        "post_restore_archive": next_release["archive"],
        "completed_at": _now(),
    }
    _write_json(output / "recovery-drill-report.json", report)
    print(json.dumps(report, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    source = subparsers.add_parser("source-package")
    source.add_argument("--output", required=True)
    source.set_defaults(handler=command_source_package)

    degrade = subparsers.add_parser("degrade")
    degrade.add_argument("--output", required=True)
    degrade.add_argument("--package", required=True)
    degrade.add_argument("--dump", required=True)
    degrade.set_defaults(handler=command_degrade)

    reconcile = subparsers.add_parser("reconcile")
    reconcile.add_argument("--output", required=True)
    reconcile.set_defaults(handler=command_reconcile)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
