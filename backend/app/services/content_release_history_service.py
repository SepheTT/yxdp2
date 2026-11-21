"""Register an already activated historical package on its source database."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from psycopg.pq import TransactionStatus

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.content_release_contract import (
    CONTENT_RECEIPT_SCHEMA_VERSION,
    ContentReleaseError,
    canonical_json_bytes,
    sha256_file,
    validate_content_archive,
)
from app.services.content_release_service import (
    _lock_content_receipt_environment,
    _receipt_hash,
    import_content_target_receipt,
)


def _readable_file(path: Path, error_code: str) -> Path:
    try:
        path = path.resolve(strict=True)
        if path.is_file():
            return path
    except OSError:
        pass
    raise ContentReleaseError(error_code)


def _asset_fingerprints(assets: Any) -> set[tuple[str, str, str]]:
    if not isinstance(assets, list) or not all(isinstance(asset, dict) for asset in assets):
        raise ContentReleaseError("historical_receipt_assets_mismatch")
    keys = ("asset_type", "asset_key", "content_hash")
    if not all(isinstance(asset.get(key), str) and asset[key] for asset in assets for key in keys):
        raise ContentReleaseError("historical_receipt_assets_mismatch")
    fingerprints = {(asset["asset_type"], asset["asset_key"], asset["content_hash"]) for asset in assets}
    if len(fingerprints) != len(assets):
        raise ContentReleaseError("historical_receipt_assets_mismatch")
    return fingerprints


def _registration_inputs(
    archive_path: Path,
    evidence_path: Path,
    receipt: dict,
    deployment: Mapping[str, Any],
    source_environment_key: str,
    target_environment_key: str,
) -> tuple[dict, dict, dict]:
    archive_path = _readable_file(archive_path, "historical_archive_unreadable")
    evidence_path = _readable_file(evidence_path, "historical_evidence_unreadable")
    try:
        archive = validate_content_archive(archive_path)
    except OSError:
        raise ContentReleaseError("historical_archive_unreadable") from None
    try:
        evidence_hash = sha256_file(evidence_path)
    except OSError:
        raise ContentReleaseError("historical_evidence_unreadable") from None

    manifest = archive.manifest
    if (
        source_environment_key != get_settings().content_environment_key
        or source_environment_key != manifest["source_environment_key"]
        or source_environment_key == target_environment_key
        or target_environment_key != manifest["target_environment_key"]
        or target_environment_key != receipt.get("target_environment_key")
    ):
        raise ContentReleaseError("historical_environment_mismatch")
    if receipt.get("schema_version") != CONTENT_RECEIPT_SCHEMA_VERSION:
        raise ContentReleaseError("content_receipt_schema_unsupported")
    if receipt.get("receipt_kind") != "activated":
        raise ContentReleaseError("historical_receipt_not_activated")
    receipt_id = receipt.get("receipt_id")
    deployment_id = receipt.get("deployment_id")
    identifiers = (receipt_id, deployment_id, receipt.get("release_id"))
    if not all(isinstance(value, str) and value and value.strip() == value for value in identifiers):
        raise ContentReleaseError("content_receipt_identity_required")
    if receipt.get("receipt_hash") != _receipt_hash(receipt):
        raise ContentReleaseError("content_receipt_hash_mismatch")
    identity = {
        "release_id": manifest["release_id"],
        "manifest_hash": manifest["manifest_hash"],
        "desired_state_hash": manifest["desired_state_hash"],
        "package_hash": archive.archive_sha256,
    }
    if any(receipt.get(key) != value for key, value in identity.items()):
        raise ContentReleaseError("content_receipt_release_identity_mismatch")
    if (
        deployment.get("deployment_id") != deployment_id
        or deployment.get("target_environment_key") != target_environment_key
        or deployment.get("status") != "activated"
        or deployment.get("is_current") is not True
        or deployment.get("archive_sha256") != identity["package_hash"]
        or any(deployment.get(key) != identity[key] for key in ("release_id", "manifest_hash", "desired_state_hash"))
    ):
        raise ContentReleaseError("historical_target_deployment_mismatch")
    smoke = receipt.get("smoke")
    if not isinstance(smoke, dict) or smoke.get("status") != "pass":
        raise ContentReleaseError("content_receipt_smoke_not_passed")
    if _asset_fingerprints(receipt.get("assets")) != _asset_fingerprints(manifest["assets"]):
        raise ContentReleaseError("historical_receipt_assets_mismatch")

    base = manifest.get("based_on") or {}
    fields = {
        "export_id": identity["release_id"],
        "export_type": "content_release_v1",
        "status": "exported",
        "source_env": source_environment_key,
        "target_env": target_environment_key,
        "target_environment_key": target_environment_key,
        "git_commit_sha": manifest["target_requirements"]["git_commit_sha"],
        "strict": True,
        "manifest_path": None,
        "based_on_receipt_id": base.get("receipt_id"),
        "base_desired_state_hash": base.get("desired_state_hash"),
        "desired_state_hash": identity["desired_state_hash"],
        "manifest_hash": identity["manifest_hash"],
        "package_hash": identity["package_hash"],
        "created_at": manifest["created_at"],
    }
    evidence = {
        "kind": "historical_archive_registration",
        "original_zip_path": str(archive_path),
        "original_zip_hash": archive.archive_sha256,
        "evidence_path": str(evidence_path),
        "evidence_hash": evidence_hash,
    }
    summary = {
        "asset_count": len(manifest["assets"]),
        "required_asset_count": sum(bool(asset.get("required", True)) for asset in manifest["assets"]),
        "file_count": archive.file_count,
        "archive_bytes": archive.archive_bytes,
        "expanded_bytes": archive.expanded_bytes,
        "families": sorted({asset["family"] for asset in manifest["assets"]}),
    }
    return fields, evidence, {"manifest": manifest, "summary": summary}


def _read_head(conn: Any, target: str, *, lock: bool) -> dict | None:
    sql = """SELECT accepted_receipt_id,accepted_receipt_json,desired_state_hash
             FROM skill_asset_exports
             WHERE export_type='content_release_v1' AND target_environment_key=%s
               AND is_receipt_head IS TRUE"""
    if not lock:
        return fetch_one(conn, sql, (target,))
    head = fetch_one(conn, sql + " FOR UPDATE", (target,))
    if head is None:
        # A writer finishing while SELECT waits can leave this statement's
        # snapshot without a matching tuple. READ COMMITTED refreshes it here.
        head = fetch_one(conn, sql + " FOR UPDATE", (target,))
    return head


def _register(
    conn: Any,
    fields: dict,
    result: dict,
    receipt: dict,
    *,
    operator: str,
    write: bool,
) -> dict:
    export_id = fields["export_id"]
    receipt_id = receipt["receipt_id"]
    target = fields["target_environment_key"]
    if write:
        _lock_content_receipt_environment(conn, target)
    existing = fetch_all(
        conn,
        """SELECT * FROM skill_asset_exports
           WHERE export_id=%s OR accepted_receipt_id=%s ORDER BY export_id""" + (" FOR UPDATE" if write else ""),
        (export_id, receipt_id),
    )
    report = {
        "mode": "execute" if write else "dry-run",
        "release_id": export_id,
        "receipt_id": receipt_id,
        "deployment_id": receipt["deployment_id"],
        "source_environment_key": fields["source_env"],
        "target_environment_key": target,
        "based_on_receipt_id": fields["based_on_receipt_id"],
        "base_desired_state_hash": fields["base_desired_state_hash"],
        "desired_state_hash": fields["desired_state_hash"],
        "manifest_hash": fields["manifest_hash"],
        "package_hash": fields["package_hash"],
        "receipt_hash": receipt["receipt_hash"],
        "summary": result["summary"],
        "provenance": result["provenance"],
    }
    if existing:
        row = existing[0]
        saved = loads_json(row.get("result_json"), {})
        old_evidence = saved.get("provenance") if isinstance(saved, dict) else None
        if (
            len(existing) != 1
            or any(row.get(key) != value for key, value in fields.items())
            or row.get("accepted_receipt_id") != receipt_id
            or row.get("accepted_receipt_kind") != "activated"
            or canonical_json_bytes(loads_json(row.get("accepted_receipt_json"), None)) != canonical_json_bytes(receipt)
            or not isinstance(old_evidence, dict)
            or canonical_json_bytes(saved.get("manifest")) != canonical_json_bytes(result["manifest"])
            or saved.get("target_schema_capabilities") != result["target_schema_capabilities"]
            or saved.get("summary") != result["summary"]
            or saved.get("blockers") != []
            or loads_json(row.get("items_json"), None) != []
            or any(
                old_evidence.get(key) != result["provenance"][key]
                for key in ("kind", "original_zip_path", "original_zip_hash", "evidence_path", "evidence_hash")
            )
        ):
            raise ContentReleaseError("historical_release_registration_conflict")
        return {**report, "duplicate": True, "would_write": False, "written": False}

    head = _read_head(conn, target, lock=write)
    head_id = str((head or {}).get("accepted_receipt_id") or "").strip() or None
    head_receipt = loads_json((head or {}).get("accepted_receipt_json"), {}) or {}
    head_hash = str(head_receipt.get("desired_state_hash") or (head or {}).get("desired_state_hash") or "").strip() or None
    if (
        (head is None) != (result["manifest"].get("based_on") is None)
        or fields["based_on_receipt_id"] != head_id
        or fields["base_desired_state_hash"] != head_hash
    ):
        raise ContentReleaseError("historical_release_base_mismatch")
    if receipt.get("previous_receipt_id") != head_id:
        raise ContentReleaseError("content_receipt_chain_stale_or_forked")
    if not write:
        return {**report, "duplicate": False, "would_write": True, "written": False}

    conn.execute(
        """INSERT INTO skill_asset_exports
           (export_id,export_type,status,source_env,target_env,target_environment_key,git_commit_sha,
            strict,manifest_path,based_on_receipt_id,base_desired_state_hash,desired_state_hash,
            manifest_hash,package_hash,created_at,items_json,result_json,created_by,updated_at)
           VALUES (%(export_id)s,%(export_type)s,%(status)s,%(source_env)s,%(target_env)s,
                   %(target_environment_key)s,%(git_commit_sha)s,%(strict)s,%(manifest_path)s,
                   %(based_on_receipt_id)s,%(base_desired_state_hash)s,%(desired_state_hash)s,
                   %(manifest_hash)s,%(package_hash)s,%(created_at)s,'[]',%(result_json)s,%(created_by)s,%(updated_at)s)""",
        {**fields, "result_json": dumps_json(result), "created_by": operator, "updated_at": utc_now_iso()},
    )
    accepted = import_content_target_receipt(conn, receipt=receipt, imported_by=operator)
    if not accepted["accepted"] or accepted["duplicate"] or accepted["receipt_id"] != receipt_id:
        raise ContentReleaseError("historical_release_registration_conflict")
    return {**report, "duplicate": False, "would_write": True, "written": True}


def register_historical_content_release(
    conn: Any,
    *,
    archive_path: Path,
    evidence_path: Path,
    receipt: Mapping[str, Any],
    deployment: Mapping[str, Any],
    source_environment_key: str,
    target_environment_key: str,
    operator: str,
    queried_address: str,
    queried_at: str,
    dry_run: bool,
) -> dict:
    """Use a fresh target state observation supplied by the trusted operator CLI."""
    assert not conn.autocommit, "historical registration requires a caller-owned transaction"
    if dry_run:
        conn.execute("SET TRANSACTION READ ONLY")
    else:
        # An idle psycopg transaction() would commit a top-level transaction
        # on exit. Require an open transaction so this block is a SAVEPOINT.
        assert conn.info.transaction_status == TransactionStatus.INTRANS, "begin outer transaction first"
    if not (operator.strip() and queried_address.strip() and queried_at.strip()):
        raise ContentReleaseError("historical_registration_provenance_required")
    receipt = dict(receipt)
    fields, evidence, result = _registration_inputs(
        archive_path, evidence_path, receipt, deployment, source_environment_key, target_environment_key
    )
    result.update(
        target_schema_capabilities=result["manifest"]["target_requirements"]["schema_capabilities"],
        blockers=[],
        provenance={
            **evidence, "operator": operator, "registered_at": utc_now_iso(),
            "queried_address": queried_address, "queried_at": queried_at,
        },
    )
    if dry_run:
        return _register(conn, fields, result, receipt, operator=operator, write=False)
    with conn.transaction():
        return _register(conn, fields, result, receipt, operator=operator, write=True)
