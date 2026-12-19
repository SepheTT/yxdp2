from __future__ import annotations

import json
import time
import os
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from app.core.config import get_settings
from app.core.storage import require_local_path
from app.core.database import dumps_json, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.content_release_contract import (
    CONTENT_RECEIPT_SCHEMA_VERSION,
    ContentReleaseError,
    canonical_json_bytes,
    extract_validated_content_archive,
    manifest_hash,
    sha256_file,
    sha256_uri,
    validate_content_archive,
)
from app.services.document_ocr_quality import REJECT_CODE, REPLACE_SOURCE_MESSAGE


CONTENT_DEPLOYMENT_SOURCE_CHANNEL = "content_release"
CONTENT_RELEASE_SCHEMA_CAPABILITIES = frozenset({"content_release_v1", "content_release_general_skills_v1"})
CONTENT_INSTALL_LEASE_SECONDS = 300

_PRE_INSTALL_STATES = frozenset({"uploaded", "preflight_failed", "preflight_passed", "install_failed"})
_VALIDATION_STATES = frozenset({"validation_required", "validation_failed", "ready_to_activate"})
_TERMINAL_STATES = frozenset({"activated", "activated_degraded", "restore_required"})


def current_build_git_commit() -> str:
    configured = str(get_settings().build_git_commit or "").strip()
    if len(configured) == 40 and all(char in "0123456789abcdef" for char in configured):
        return configured
    try:
        completed = subprocess.run(
            ["git", "-C", str(get_settings().repo_root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    value = completed.stdout.strip() if completed.returncode == 0 else ""
    return value if len(value) == 40 else ""


def _load_deployment(conn: Any, deployment_id: str, *, lock: bool = False) -> dict[str, Any]:
    suffix = " FOR UPDATE" if lock else ""
    row = fetch_one(
        conn,
        "SELECT * FROM skill_asset_imports WHERE import_id=%s" + suffix,
        (deployment_id,),
    )
    if not row or not str(row.get("archive_path") or "").strip():
        raise ContentReleaseError("content_deployment_not_found")
    return dict(row)


def _items(conn: Any, deployment_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """SELECT * FROM content_deployment_items
           WHERE import_id=%s ORDER BY asset_type,asset_key""",
        (deployment_id,),
    )


def _project_item(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "asset_type": row.get("asset_type"),
        "asset_key": row.get("asset_key"),
        "family": row.get("family"),
        "content_hash": row.get("content_hash"),
        "required": bool(row.get("required")),
        "status": row.get("status"),
        "target_refs": loads_json(row.get("target_refs_json"), {}) or {},
        "proof_refs": loads_json(row.get("proof_refs_json"), {}) or {},
        "error_code": row.get("error_code"),
        "error_detail": row.get("error_detail"),
        "job_generation": int(row.get("job_generation") or 0),
        "attempt_count": int(row.get("attempt_count") or 0),
        "row_version": int(row.get("row_version") or 1),
    }


def _ocr_rejection_error() -> ContentReleaseError:
    return ContentReleaseError(REJECT_CODE, category="remediation_required", detail=f"需更换原件。{REPLACE_SOURCE_MESSAGE}")


def _allowed_actions(status: str, items: list[dict[str, Any]]) -> list[str]:
    if status in {"uploaded", "preflight_failed"}:
        return ["preflight"]
    if status in {"preflight_passed", "install_failed"}:
        return ["install"]
    if status in {"installing", "indexing"}:
        return []
    if status in _VALIDATION_STATES:
        actions = ["validate"] if any(item.get("status") != "validated" for item in items) else []
        if any(item.get("target_refs", {}).get("install_stage") == "awaiting_single_publish" for item in items):
            actions.append("prepare_batch")
        if any(item.get("target_refs", {}).get("publication", {}).get("stage") == "published" for item in items):
            actions.append("restore_handoff")
        if status == "ready_to_activate":
            actions.append("activate")
        return actions
    if status == "activated_pending_smoke":
        return ["smoke_retry"]
    if status == "activated_degraded":
        return ["smoke_retry", "restore_handoff"]
    if status == "restore_required":
        return ["restore_handoff"]
    if status == "activated":
        return ["download_receipt"]
    return []


def _ui_step(status: str) -> int:
    if status == "uploaded":
        return 1
    if status.startswith("preflight"):
        return 2
    if status in {"installing", "indexing", "install_failed", "staged"}:
        return 3
    if status in _VALIDATION_STATES:
        return 4
    return 5


def _project_deployment(conn: Any, row: Mapping[str, Any]) -> dict[str, Any]:
    raw_items = _items(conn, str(row["import_id"]))
    item_rows = [_project_item(item) for item in raw_items]
    result = loads_json(row.get("result_json"), {}) or {}
    # Candidates are picker data, not deployment evidence. Keep legacy snapshots
    # readable; new preflight results compute the same inventory on read instead
    # of duplicating it in every deployment. Decision validation already rechecks
    # the live inventory under locks in _check_target_decisions.
    candidates = result.get("replacement_candidates")
    if candidates is None and "removals" in result:
        candidates = _replacement_candidates(conn, raw_items)
        # Activation archives chosen targets. Keep those selected options visible
        # in the disabled historical picker without saving unrelated inventory.
        selected_ids = set((result.get("target_decisions") or {}).get("replacements", {}).values())
        live_ids = {candidate["skill_id"] for candidate in candidates}
        candidates.extend(candidate for candidate in result.get("replacement_candidate_selections", [])
                          if candidate["skill_id"] in selected_ids and candidate["skill_id"] not in live_ids)
    status = str(row.get("status") or "")
    return {
        "deployment_id": row.get("import_id"),
        "release_id": row.get("release_id") or row.get("source_export_id"),
        "target_environment_key": row.get("target_environment_key"),
        "status": status,
        "ui_step": _ui_step(status),
        "allowed_actions": [] if row.get("error_code") == REJECT_CODE else _allowed_actions(status, item_rows),
        "base_desired_state_hash": row.get("base_desired_state_hash"),
        "desired_state_hash": row.get("desired_state_hash"),
        "manifest_hash": row.get("manifest_hash"),
        "archive_sha256": row.get("package_hash"),
        "archive_bytes": row.get("archive_bytes"),
        "expanded_bytes": row.get("expanded_bytes"),
        "file_count": row.get("file_count"),
        "is_current": bool(row.get("is_current")),
        "job_generation": int(row.get("job_generation") or 0),
        "job_id": row.get("job_id"),
        "error_code": row.get("error_code"),
        "error_detail": row.get("error_detail"),
        "summary": result.get("summary") or {},
        "blockers": result.get("blockers") or [],
        "maintenance": result.get("maintenance") or {},
        "removals": result.get("removals"),
        "replacement_candidates": candidates or [],
        "target_decisions": result.get("target_decisions") or {},
        "receipt": result.get("receipt"),
        "items": item_rows,
        "row_version": int(row.get("row_version") or 1),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def get_content_deployment(conn: Any, deployment_id: str) -> dict[str, Any]:
    return _project_deployment(conn, _load_deployment(conn, deployment_id))


def create_content_deployment_from_archive(
    conn: Any,
    *,
    incoming_path: Path,
    created_by: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    validated = validate_content_archive(incoming_path)
    manifest = validated.manifest
    target_environment_key = str(manifest["target_environment_key"])
    idempotency_key = str(idempotency_key or "").strip() or None
    if idempotency_key:
        existing = fetch_one(
            conn,
            """SELECT * FROM skill_asset_imports
               WHERE target_environment_key=%s AND idempotency_key=%s""",
            (target_environment_key, idempotency_key),
        )
        if existing:
            return _project_deployment(conn, existing)
    duplicate = fetch_one(
        conn,
        """SELECT * FROM skill_asset_imports
           WHERE release_id=%s AND package_hash=%s AND target_environment_key=%s
           ORDER BY created_at DESC LIMIT 1""",
        (manifest["release_id"], validated.archive_sha256, target_environment_key),
    )
    if duplicate:
        return _project_deployment(conn, duplicate)

    deployment_id = str(uuid.uuid4())
    root = get_settings().skill_asset_repo_root / "content-deployments" / deployment_id
    root.mkdir(parents=True, exist_ok=False)
    archive_path = root / "release.zip"
    try:
        shutil.copyfile(incoming_path, archive_path)
        os.chmod(archive_path, 0o600)
        if sha256_file(archive_path) != validated.archive_sha256:
            raise ContentReleaseError("archive_copy_hash_mismatch")
        now = utc_now_iso()
        result = {
            "manifest": manifest,
            "summary": {
                "asset_count": len(manifest["assets"]),
                "required_asset_count": sum(1 for item in manifest["assets"] if item.get("required")),
                "families": sorted({str(item.get("family")) for item in manifest["assets"]}),
            },
            "blockers": [],
            "maintenance": {
                "required_from_step": 3,
                "operator_confirmation_required": True,
                "write_fence_active": False,
            },
        }
        based_on = manifest.get("based_on") if isinstance(manifest.get("based_on"), dict) else {}
        conn.execute(
            """INSERT INTO skill_asset_imports(
                 import_id,source_export_id,source_git_commit_sha,manifest_path,package_hash,
                 status,result_json,release_id,target_environment_key,base_desired_state_hash,
                 desired_state_hash,manifest_hash,archive_path,archive_bytes,expanded_bytes,
                 file_count,is_current,job_generation,idempotency_key,row_version,
                 created_by,created_at,updated_at
               ) VALUES(%s,%s,%s,%s,%s,'uploaded',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        FALSE,0,%s,1,%s,%s,%s)""",
            (
                deployment_id,
                manifest["release_id"],
                manifest["target_requirements"]["git_commit_sha"],
                str(root / "manifest.json"),
                validated.archive_sha256,
                dumps_json(result),
                manifest["release_id"],
                target_environment_key,
                based_on.get("desired_state_hash"),
                manifest["desired_state_hash"],
                manifest["manifest_hash"],
                str(archive_path),
                validated.archive_bytes,
                validated.expanded_bytes,
                validated.file_count,
                idempotency_key,
                created_by,
                now,
                now,
            ),
        )
        for asset in manifest["assets"]:
            conn.execute(
                """INSERT INTO content_deployment_items(
                     import_id,asset_type,asset_key,family,content_hash,required,status,
                     job_generation,attempt_count,row_version,created_at,updated_at
                   ) VALUES(%s,%s,%s,%s,%s,%s,'uploaded',0,0,1,%s,%s)""",
                (
                    deployment_id,
                    asset["asset_type"],
                    asset["asset_key"],
                    asset["family"],
                    asset["content_hash"],
                    bool(asset.get("required", True)),
                    now,
                    now,
                ),
            )
        (root / "manifest.json").write_bytes(canonical_json_bytes(manifest) + b"\n")
        os.chmod(root / "manifest.json", 0o600)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return get_content_deployment(conn, deployment_id)


def _live_ref_exists(conn: Any, managed: Mapping[str, Any]) -> bool:
    refs = loads_json(managed.get("target_refs_json"), {}) or {}
    asset_type = str(managed.get("asset_type") or "")
    if asset_type in {"skill", "workflow"}:
        return bool(
            fetch_one(
                conn,
                """SELECT 1 FROM skill_versions
                   WHERE skill_id=%s AND skill_version_id=%s""",
                (refs.get("skill_id"), refs.get("skill_version_id")),
            )
        )
    if asset_type == "knowledge":
        return bool(fetch_one(conn, "SELECT 1 FROM kb_documents WHERE doc_id=%s", (refs.get("kb_doc_id"),)))
    return False


def _staged_target_refs_exist(
    conn: Any,
    item: Mapping[str, Any],
    refs: Mapping[str, Any],
) -> bool:
    family = str(item.get("family") or "")
    if family == "general_skill":
        try:
            if refs.get("content_projection_hash") != item.get("content_hash"):
                return False
            if refs.get("install_stage") == "version_saved":
                return bool(fetch_one(conn, "SELECT 1 FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s",
                                     (refs.get("skill_id"), refs.get("skill_version_id"))))
            _check_general_target(conn, item, refs)
            return True
        except (ContentReleaseError, KeyError, OSError):
            return False
    if family in {"general_workflow_v2"}:
        return bool(
            refs.get("skill_id")
            and refs.get("skill_version_id")
            and fetch_one(
                conn,
                """SELECT 1 FROM skill_versions
                   WHERE skill_id=%s AND skill_version_id=%s""",
                (refs.get("skill_id"), refs.get("skill_version_id")),
            )
        )
    if family == "uploaded_knowledge":
        if refs.get("knowledge_metadata"):
            try:
                _check_general_knowledge_refs(conn, refs)
            except (ContentReleaseError, OSError):
                return False
        return bool(
            refs.get("kb_doc_id")
            and refs.get("file_id")
            and fetch_one(
                conn,
                """SELECT 1 FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
                   WHERE d.doc_id=%s AND f.file_id=%s""",
                (refs.get("kb_doc_id"), refs.get("file_id")),
            )
        )
    if family == "distilled_knowledge":
        return bool(
            refs.get("kb_doc_id")
            and refs.get("distilled_document_id")
            and refs.get("distilled_version_id")
            and fetch_one(
                conn,
                """SELECT 1
                   FROM distilled_document_versions v
                   JOIN distilled_documents d ON d.document_id=v.document_id
                   JOIN kb_documents k ON k.doc_id=%s
                   WHERE d.document_id=%s AND v.version_id=%s""",
                (
                    refs.get("kb_doc_id"),
                    refs.get("distilled_document_id"),
                    refs.get("distilled_version_id"),
                ),
            )
        )
    return False


def _unmanaged_collision(conn: Any, asset: Mapping[str, Any]) -> str | None:
    asset_key = str(asset.get("asset_key") or "")
    family = str(asset.get("family") or "")
    if family in {"general_workflow_v2", "general_skill"}:
        skill_code = asset_key.removeprefix("skill:")
        if fetch_one(conn, "SELECT 1 FROM skills WHERE skill_code=%s", (skill_code,)):
            return "unmanaged_asset_key_collision"
    elif family == "uploaded_knowledge":
        source_doc_id = asset_key.removeprefix("kb:")
        if fetch_one(conn, "SELECT 1 FROM kb_documents WHERE doc_id=%s", (source_doc_id,)):
            return "unmanaged_asset_key_collision"
    elif family == "distilled_knowledge":
        source_document_id = asset_key.removeprefix("distilled:")
        if fetch_one(conn, "SELECT 1 FROM distilled_documents WHERE document_id=%s", (source_document_id,)):
            return "unmanaged_asset_key_collision"
    return None


def preflight_content_deployment(
    conn: Any,
    deployment_id: str,
    *,
    backup_receipt: Mapping[str, Any] | None = None,
    confirmed_removals: list[str] | None = None,
    retained_removals: list[str] | None = None,
    replacements: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    row = _load_deployment(conn, deployment_id, lock=True)
    if row.get("error_code") == REJECT_CODE:
        raise _ocr_rejection_error()
    status = str(row.get("status") or "")
    result = loads_json(row.get("result_json"), {}) or {}
    has_decisions = any(value is not None for value in (confirmed_removals, retained_removals, replacements))

    def check_decisions() -> None:
        if has_decisions:
            result["target_decisions"], _, _ = _check_target_decisions(
                conn, {**row, "result_json": dumps_json(result)}, confirmed_removals=confirmed_removals,
                retained_removals=retained_removals, replacements=replacements)

    missing_removals = "removals" not in result
    if status in ({"preflight_passed", "install_failed"} | _VALIDATION_STATES) and (
        missing_removals or (has_decisions and status in _VALIDATION_STATES)
    ):
        # Upgrade an in-flight deployment's missing lifecycle check without
        # reinstalling assets, losing proofs, or changing its maintenance fence.
        items = _plan_items(conn, deployment_id)
        removals, blockers = _removal_blockers(
            conn, target_environment_key=row["target_environment_key"], desired_items=items)
        result["removals"] = _project_removals(conn, removals, blockers)
        result.pop("replacement_candidates", None)
        if missing_removals:
            result["target_decisions"] = {**(result.get("target_decisions") or {}),
                                          "confirmed_removals": [], "retained_removals": []}
        check_decisions()
        conn.execute("""UPDATE skill_asset_imports SET result_json=%s,row_version=row_version+1,updated_at=%s
            WHERE import_id=%s""", (dumps_json(result), utc_now_iso(), deployment_id))
        return get_content_deployment(conn, deployment_id)
    if status not in _PRE_INSTALL_STATES:
        raise ContentReleaseError(
            "content_deployment_preflight_state_invalid",
            current_state=status,
            target_step=_ui_step(status),
        )
    archive = Path(str(row["archive_path"])).resolve(strict=True)
    validated = validate_content_archive(archive)
    manifest = validated.manifest
    blockers: list[dict[str, Any]] = []

    def block(code: str, detail: str) -> None:
        blockers.append(
            ContentReleaseError(
                code,
                category="remediation_required",
                detail=detail,
                current_state=status,
                target_step=2,
            ).as_dict()
        )

    if validated.archive_sha256 != row.get("package_hash"):
        block("archive_hash_mismatch", "上传后的发布包 SHA256 已变化")
    if manifest["manifest_hash"] != row.get("manifest_hash") or manifest_hash(manifest) != row.get("manifest_hash"):
        block("manifest_hash_mismatch", "manifest 与上传记录不一致")
    configured_environment = str(get_settings().content_environment_key)
    if manifest["target_environment_key"] != configured_environment:
        block(
            "target_environment_mismatch",
            f"发布包目标为 {manifest['target_environment_key']}，本机为 {configured_environment}",
        )
    live_commit = current_build_git_commit()
    required_commit = str(manifest["target_requirements"]["git_commit_sha"])
    if not live_commit:
        block("target_build_identity_unavailable", "本机无法证明当前应用构建身份")
    elif live_commit != required_commit:
        block("target_build_mismatch", f"发布包要求 {required_commit[:12]}，本机为 {live_commit[:12]}")
    required_capabilities = set(manifest["target_requirements"]["schema_capabilities"])
    if not required_capabilities.issubset(CONTENT_RELEASE_SCHEMA_CAPABILITIES):
        block("target_schema_capability_mismatch", "本机缺少发布包要求的 schema capability")
    if any(
        str(asset.get("family") or "") in {"uploaded_knowledge", "distilled_knowledge"}
        for asset in manifest.get("assets") or []
        if isinstance(asset, dict)
    ):
        from app.services.knowledge_ocr_policy_service import cutover_allowed, get_ocr_policy

        if not cutover_allowed(get_ocr_policy(conn)):
            block(
                "knowledge_ocr_policy_confirmation_required",
                "院内管理员必须先明确保存知识文档 OCR 策略（可选择禁用、院内可信或外部已授权）",
            )

    current = fetch_one(
        conn,
        """SELECT * FROM skill_asset_imports
           WHERE target_environment_key=%s AND is_current IS TRUE
           FOR UPDATE""",
        (configured_environment,),
    )
    based_on = manifest.get("based_on") if isinstance(manifest.get("based_on"), dict) else None
    if current is None and based_on is not None:
        block("deployment_base_missing", "目标没有 current state，但发布包声明了增量 base")
    elif current is not None and based_on is None:
        block("fresh_baseline_requires_empty_target", "目标已有 current state，不能部署无 base 的基线包")
    elif current is not None and based_on is not None:
        current_result = loads_json(current.get("result_json"), {}) or {}
        current_receipt = current_result.get("receipt") if isinstance(current_result.get("receipt"), dict) else {}
        if based_on.get("desired_state_hash") != current.get("desired_state_hash"):
            block("deployment_base_mismatch", "发布包 base hash 不是目标当前状态")
        if based_on.get("receipt_id") != current_receipt.get("receipt_id"):
            block("deployment_base_receipt_mismatch", "发布包 base receipt 不是目标当前回执")
        receipt = dict(backup_receipt or {})
        if not (
            receipt.get("status") == "verified"
            and receipt.get("target_environment_key") == configured_environment
            and str(receipt.get("backup_id") or "").strip()
            and str(receipt.get("manifest_hash") or "").startswith("sha256:")
            and receipt.get("current_release_id") == current.get("release_id")
            and receipt.get("current_desired_state_hash") == current.get("desired_state_hash")
            and receipt.get("current_receipt_id") == current_receipt.get("receipt_id")
        ):
            block("verified_backup_receipt_required", "增量安装前必须提供本目标刚完成的可恢复备份回执")

    for item in _items(conn, deployment_id):
        managed = fetch_one(
            conn,
            """SELECT * FROM content_managed_assets
               WHERE target_environment_key=%s AND asset_type=%s AND asset_key=%s""",
            (configured_environment, item["asset_type"], item["asset_key"]),
        )
        if item["family"] == "general_skill":
            continue  # Full content/source/collision checks below, including retry refs.
        if managed:
            if not _live_ref_exists(conn, managed):
                block("managed_asset_drift", f"受管资产 {item['asset_key']} 的目标引用已漂移")
        else:
            collision = _unmanaged_collision(conn, item)
            if collision:
                block(collision, f"目标已存在同 key 的非受管资产 {item['asset_key']}")

    try:
        _check_general_install_plan(conn, manifest, archive, str(row.get("created_by") or "system"), deployment_id)
    except ContentReleaseError as exc:
        block(exc.code, exc.detail or exc.code)

    free_bytes = shutil.disk_usage(get_settings().storage_root).free
    required_free = int(validated.expanded_bytes * 3 + validated.archive_bytes)
    if free_bytes < required_free:
        block("insufficient_disk_space", f"至少需要 {required_free} 字节空闲空间")

    result = loads_json(row.get("result_json"), {}) or {}
    plan_items = _plan_items(conn, deployment_id)
    removals, removal_blockers = _removal_blockers(
        conn, target_environment_key=configured_environment, desired_items=plan_items)
    result["removals"] = _project_removals(conn, removals, removal_blockers)
    result.pop("replacement_candidates", None)
    for problem in removal_blockers:
        # A reference blocker can be resolved by a replacement selection made
        # after preflight. Keep it on the removal row; install rechecks it.
        if problem["code"] != "managed_asset_in_use_by_unmanaged_consumer":
            block(problem["code"], _removal_reason(problem))
    result["blockers"] = blockers
    result["preflight"] = {
        "checked_at": utc_now_iso(),
        "live_git_commit": live_commit,
        "required_git_commit": required_commit,
        "free_bytes": free_bytes,
        "required_free_bytes": required_free,
        "base_release_id": (current or {}).get("release_id"),
        "backup_receipt": dict(backup_receipt or {}) if current else None,
    }
    check_decisions()
    next_status = "preflight_failed" if blockers else "preflight_passed"
    conn.execute(
        """UPDATE skill_asset_imports
           SET status=%s,result_json=%s,error_code=%s,error_detail=%s,
               row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
        (
            next_status,
            dumps_json(result),
            blockers[0]["code"] if blockers else None,
            blockers[0]["detail"] if blockers else None,
            utc_now_iso(),
            deployment_id,
        ),
    )
    conn.execute(
        """UPDATE content_deployment_items
           SET status=%s,error_code=NULL,error_detail=NULL,row_version=row_version+1,updated_at=%s
           WHERE import_id=%s""",
        ("preflight_failed" if blockers else "preflight_passed", utc_now_iso(), deployment_id),
    )
    return get_content_deployment(conn, deployment_id)


def _safe_staging_path(root: Path, relative: str) -> Path:
    pure = PurePosixPath(str(relative or ""))
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise ContentReleaseError("staging_payload_path_unsafe")
    target = (root / pure.as_posix()).resolve(strict=True)
    try:
        target.relative_to(root.resolve(strict=True))
    except ValueError as exc:
        raise ContentReleaseError("staging_payload_path_unsafe") from exc
    return target


def _read_json_file(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContentReleaseError(code) from exc
    if not isinstance(value, dict):
        raise ContentReleaseError(code)
    return value


def _manifest_asset(manifest: Mapping[str, Any], item: Mapping[str, Any]) -> dict[str, Any]:
    for asset in manifest.get("assets") or []:
        if (
            isinstance(asset, dict)
            and asset.get("asset_type") == item.get("asset_type")
            and asset.get("asset_key") == item.get("asset_key")
        ):
            return dict(asset)
    raise ContentReleaseError("deployment_asset_manifest_missing")






def _materialize_workflow_v2(
    conn: Any,
    *,
    deployment_id: str,
    item: Mapping[str, Any],
    asset: Mapping[str, Any],
    staging_root: Path,
    created_by: str,
    managed: Mapping[str, Any] | None,
) -> dict[str, Any]:
    prefix = str(asset["payload_prefix"])
    payload = _read_json_file(
        _safe_staging_path(staging_root, f"{prefix}/workflow.json"),
        "workflow_v2_payload_invalid",
    )
    if payload.get("schema_version") != "yxdp2_workflow_v2_asset/v1":
        raise ContentReleaseError("workflow_v2_payload_schema_unsupported")
    skill_payload = payload.get("skill") if isinstance(payload.get("skill"), dict) else {}
    version_payload = payload.get("version") if isinstance(payload.get("version"), dict) else {}
    definition = payload.get("editable_definition")
    if not isinstance(definition, dict) or definition.get("format") != "general_workflow_v2":
        raise ContentReleaseError("workflow_v2_definition_required")
    skill_config = version_payload.get("skill_config")
    if not isinstance(skill_config, dict):
        skill_config = {}
    if skill_config.get("external_operations"):
        raise ContentReleaseError("workflow_v2_external_operation_unsupported")
    from app.services.skill_service import create_skill, create_skill_version

    managed_refs = loads_json((managed or {}).get("target_refs_json"), {}) or {}
    skill_id = str(managed_refs.get("skill_id") or "")
    if skill_id:
        existing = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id=%s", (skill_id,))
        if not existing:
            raise ContentReleaseError("managed_asset_drift")
    else:
        try:
            skill_id = create_skill(
                conn,
                {
                    "skill_name": skill_payload.get("skill_name"),
                    "skill_code": skill_payload.get("skill_code"),
                    "skill_category": skill_payload.get("skill_category") or "general",
                    "applicable_review_type": skill_payload.get("applicable_review_type") or "general_task",
                    "skill_scope": skill_payload.get("skill_scope") or "general",
                    "capability_type": skill_payload.get("capability_type"),
                    "execution_profile": skill_payload.get("execution_profile") or "general_flexible",
                    "skill_kind": skill_payload.get("skill_kind") or "workflow",
                    "domain_engine": skill_payload.get("domain_engine") or "general",
                    "capability_family": skill_payload.get("capability_family"),
                    "domain_profile": skill_payload.get("domain_profile"),
                    "default_launch_contract": skill_payload.get("default_launch_contract"),
                    "visibility_scope": "system",
                    "owner_user_id": created_by,
                    "updated_by": created_by,
                },
            )
        except Exception as exc:
            raise ContentReleaseError("workflow_v2_skill_materialize_failed", detail=str(exc)) from exc
    create_payload = {
        "version_label": version_payload.get("version_label") or "content-release",
        "clinical_intent": version_payload.get("clinical_intent"),
        "logic_notes": version_payload.get("logic_notes"),
        "contraindication_notes": version_payload.get("contraindication_notes"),
        "input_schema": version_payload.get("input_schema") or {},
        "output_schema": version_payload.get("output_schema") or {},
        "skill_config": skill_config,
        "section_schema": version_payload.get("section_schema"),
        "facts_contract": version_payload.get("facts_contract"),
        "report_template": version_payload.get("report_template"),
        "authoring_meta": version_payload.get("authoring_meta"),
        "reasoning_schema": version_payload.get("reasoning_schema"),
        "rule_templates": version_payload.get("rule_templates") or [],
        "risk_mapping_rules": version_payload.get("risk_mapping_rules") or [],
        "runtime_mode": "workflow",
        "runtime_adapter": "workflow",
        "execution_protocol": version_payload.get("execution_protocol") or "code_block_v1",
        "launch_contract": version_payload.get("launch_contract"),
        "entry_shell_policy": version_payload.get("entry_shell_policy"),
        "output_object_types": version_payload.get("output_object_types") or [],
        "method_version": version_payload.get("method_version"),
        "method_compile_hash": version_payload.get("method_compile_hash"),
        "evidence_convergence": version_payload.get("evidence_convergence"),
        "tool_runtime_tools": version_payload.get("tool_runtime_tools"),
        "workflow_definition": definition,
    }
    try:
        version_id = create_skill_version(conn, skill_id, create_payload, caller_is_admin=True)
    except Exception as exc:
        raise ContentReleaseError("workflow_v2_version_materialize_failed", detail=str(exc)) from exc
    conn.execute(
        """UPDATE skill_versions
           SET source_type=%s,source_ref=%s,authoring_source=%s,bundle_status='staging',is_published=0
           WHERE skill_version_id=%s""",
        (
            CONTENT_DEPLOYMENT_SOURCE_CHANNEL,
            f"content_release:{deployment_id}:{item['asset_key']}",
            str(version_payload.get("authoring_source") or "manual"),
            version_id,
        ),
    )
    input_schema = version_payload.get("input_schema") if isinstance(version_payload.get("input_schema"), dict) else {}
    validation_inputs = {
        str(field.get("key")): str(field.get("default") or "院内部署验证")
        for field in (input_schema.get("fields") or [])
        if isinstance(field, dict) and field.get("required") and str(field.get("key") or "").strip()
    }
    return {
        "skill_id": skill_id,
        "skill_version_id": version_id,
        "skill_code": skill_payload.get("skill_code"),
        "owner_user_id": created_by,
        "validation_inputs": validation_inputs,
    }


def _check_general_install_plan(conn: Any, manifest: Mapping[str, Any], archive: Path, created_by: str, deployment_id: str = "") -> None:
    if not any(a["family"] == "general_skill" for a in manifest["assets"]):
        return
    with zipfile.ZipFile(archive) as package:
        planned_names: set[str] = set()

        def check_planned_name(payload: Mapping) -> None:
            name = payload["skill"].get("skill_name")
            if not isinstance(name, str) or not name.strip():
                raise ContentReleaseError("general_skill_identity_required")
            if name in planned_names:
                raise ContentReleaseError("general_skill_upgrade_name_collision")
            planned_names.add(name)

        for asset in manifest["assets"]:
            if asset["family"] == "general_skill":
                payload = json.loads(package.read(asset["payload_prefix"] + "/asset.json"))
                check_planned_name(payload)
                managed = fetch_one(conn, "SELECT * FROM content_managed_assets WHERE target_environment_key=%s AND asset_type=%s AND asset_key=%s",
                                    (manifest["target_environment_key"], asset["asset_type"], asset["asset_key"]))
                # Retry's own staged creation is not an unmanaged collision.
                staged = fetch_one(conn, "SELECT target_refs_json FROM content_deployment_items WHERE import_id=%s AND asset_key=%s",
                                   (deployment_id, asset["asset_key"]))
                refs = loads_json((staged or {}).get("target_refs_json"), {}) or {}
                if refs:
                    if refs.get("source_identity") != _general_source_identity(manifest, asset):
                        raise ContentReleaseError("general_skill_source_identity_mismatch")
                    if not _staged_target_refs_exist(conn, asset, refs):
                        raise ContentReleaseError("staged_asset_drift")
                else:
                    _check_general_upgrade(conn, manifest, asset, payload, managed)
            elif asset["family"] == "general_workflow_v2":
                payload = json.loads(package.read(asset["payload_prefix"] + "/workflow.json"))
                if payload.get("projection_version") == "general_batch_content/v1":
                    check_planned_name(payload)
                    managed = fetch_one(conn, "SELECT * FROM content_managed_assets WHERE target_environment_key=%s AND asset_type=%s AND asset_key=%s",
                                        (manifest["target_environment_key"], asset["asset_type"], asset["asset_key"]))
                    _check_general_batch_upgrade(conn, manifest, asset, payload, managed)
            elif asset["family"] == "uploaded_knowledge":
                metadata = json.loads(package.read(asset["payload_prefix"] + "/asset.json"))
                source_names = [name for name in package.namelist() if name.startswith(asset["payload_prefix"] + "/") and name != asset["payload_prefix"] + "/asset.json"]
                if len(source_names) != 1:
                    raise ContentReleaseError("uploaded_knowledge_source_file_invalid")
                _validate_general_knowledge_bytes(metadata, package.read(source_names[0]), asset)
                _general_document_candidate(conn, metadata, created_by)
                managed = fetch_one(conn, "SELECT target_refs_json FROM content_managed_assets WHERE target_environment_key=%s AND asset_type=%s AND asset_key=%s",
                                    (manifest["target_environment_key"], asset["asset_type"], asset["asset_key"]))
                if managed:
                    refs = loads_json(managed["target_refs_json"], {}) or {}
                    if not refs.get("knowledge_metadata"):
                        raise ContentReleaseError("general_knowledge_managed_metadata_missing")
                    _check_general_knowledge_refs(conn, refs)
                    if refs["source_sha256"] != metadata["source_sha256"]:
                        raise ContentReleaseError("general_knowledge_target_file_drift")


def _validate_general_knowledge_bytes(metadata: Mapping[str, Any], source: bytes, asset: Mapping[str, Any]) -> None:
    if metadata.get("schema_version") != "yxdp2_uploaded_knowledge_asset/v1" or metadata.get("target_scope") != {"visibility_scope": "system", "kb_tier": "system"}:
        raise ContentReleaseError("general_knowledge_scope_unsupported")
    if sha256_uri(source) != metadata.get("source_sha256") or len(source) != metadata.get("source_size_bytes"):
        raise ContentReleaseError("uploaded_knowledge_source_hash_mismatch")
    if sha256_uri(canonical_json_bytes(metadata) + b"\n" + source) != asset.get("content_hash"):
        raise ContentReleaseError("general_knowledge_content_hash_mismatch")


def _general_source_identity(manifest: Mapping[str, Any], asset: Mapping[str, Any]) -> dict:
    source = asset.get("source_identity") or {}
    if not isinstance(source, dict) or any(not isinstance(source.get(k), str) or not source[k].strip() for k in ("skill_id", "skill_version_id")):
        raise ContentReleaseError("general_skill_source_identity_required")
    return {"environment": manifest["source_environment_key"], "skill_id": source["skill_id"]}


def _general_payload(staging_root: Path, asset: Mapping[str, Any]) -> dict:
    return _read_json_file(_safe_staging_path(staging_root, asset["payload_prefix"]) / "asset.json",
                           "general_skill_payload_invalid")


def _general_target_payload(conn: Any, refs: Mapping[str, Any]) -> dict:
    """Read actual config/bundle/bindings; invert only the named reference slots."""
    from copy import deepcopy
    from app.services.content_release_service import _general_configuration
    payload = deepcopy(refs["source_payload"])
    row = fetch_one(conn, """SELECT row_to_json(s) AS skill,row_to_json(v) AS version
        FROM skills s JOIN skill_versions v ON v.skill_id=s.skill_id
        WHERE s.skill_id=%s AND v.skill_version_id=%s""", (refs["skill_id"], refs["skill_version_id"]))
    if not row:
        raise ContentReleaseError("general_skill_target_missing")
    skill, version = _general_configuration(row["skill"], row["version"])
    payload["skill"], payload["version"] = skill, version
    _restore_packet_reference_sources(conn, version, refs)
    target_docs = refs.get("document_map") or {}
    pending_packet = refs.get('packet_references_pending', False)
    for dep in payload["dependencies"]:
        if dep["family"] == "uploaded_knowledge":
            if not pending_packet:
                dep["source_refs"] = {"doc_id": target_docs[dep["asset_key"]]}
    if pending_packet and 'kb_scope' in version['skill_config']:
        # Packet selectors retain their valid source scope until target indexing
        # completes. Compare the already mapped KB scope in that same namespace.
        inverse_docs = {target_docs[d['asset_key']]: d['source_refs']['doc_id']
                        for d in payload['dependencies'] if d['family'] == 'uploaded_knowledge'}
        version['skill_config']['kb_scope']['doc_ids'] = [inverse_docs.get(d, d)
            for d in version['skill_config']['kb_scope']['doc_ids']]
    # Invert the exact target backlink for content comparison; source IDs are audit only.
    source_meta = refs["source_payload"]["version"]["authoring_meta"]
    release_meta = version.get("authoring_meta", {}).get("content_release") or {}
    if release_meta != refs["release_metadata"]:
        raise ContentReleaseError("general_skill_target_provenance_drift")
    source_bundle = refs["source_payload"]["version"].get("authoring_bundle")
    target_bundle = version.get("authoring_bundle")
    meta_pairs = [(source_meta, version["authoring_meta"])]
    if isinstance(source_bundle, dict) and isinstance(source_bundle.get("authoring_meta"), dict):
        meta_pairs.append((source_bundle["authoring_meta"],
                           target_bundle.get("authoring_meta") if isinstance(target_bundle, dict) else None))
    for index, (original_meta, target_meta) in enumerate(meta_pairs):
        for key in ("table_batch_intent", "table_batch_entry"):
            if key in original_meta:
                # Only the primary metadata owns the target lifecycle backlink.
                # The creation-time bundle mirror remains pending; never accept
                # a source/foreign target pin there as runtime authorization.
                expected = refs.get("batch_link") if index == 0 and key == "table_batch_entry" else None
                if not isinstance(target_meta, dict) or target_meta.get(key) != expected:
                    raise ContentReleaseError("general_skill_pending_batch_drift")
                target_meta[key] = deepcopy(original_meta[key])
    from app.services.skill_reference_scope_service import candidate, meta as reference_meta, matches_current
    basis = candidate(row['version'])
    if basis is not None and not row['version'].get('is_published'):
        if not matches_current(conn, refs['skill_id'], basis['baseline']):
            raise ContentReleaseError('general_skill_live_reference_baseline_drift')
        bindings = basis['members']
    else:
        bindings = fetch_all(conn, "SELECT * FROM skill_kb_bindings WHERE skill_id=%s", (refs["skill_id"],))
        if basis is not None and (reference_meta(row['version']).get('published_reference_basis') != basis
                or not matches_current(conn, refs['skill_id'], basis)):
            raise ContentReleaseError('general_skill_published_reference_drift')
    inverse = {doc: key for key, doc in target_docs.items()}
    if len(inverse) != len(target_docs) or any(b["doc_id"] not in inverse for b in bindings):
        raise ContentReleaseError("general_skill_binding_drift")
    payload["bindings"] = [dict(asset_key=inverse[b["doc_id"]], role=b["binding_role"],
        scope=b["binding_scope"], enabled=bool(b["enabled"]), priority=b["priority"]) for b in bindings]
    bundle = row["version"].get("bundle_root_path")
    payload["bundle_files"] = []
    if bundle:
        root = Path(bundle).resolve(strict=True)
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise ContentReleaseError("general_skill_target_bundle_unsafe")
            if path.is_file():
                payload["bundle_files"].append(dict(path=path.relative_to(root).as_posix(),
                    size_bytes=path.stat().st_size, sha256=sha256_file(path)))
    return payload


def _check_general_target(conn: Any, item: Mapping[str, Any], refs: Mapping[str, Any], *, published: bool = False) -> None:
    from app.services.general_skill_release_codec import general_skill_content_hash
    if refs.get("content_projection_hash") != item.get("content_hash"):
        raise ContentReleaseError("general_skill_target_hash_mismatch")
    if general_skill_content_hash(_general_target_payload(conn, refs)) != item["content_hash"]:
        raise ContentReleaseError("general_skill_target_content_drift")
    if published:
        version = fetch_one(conn, "SELECT is_published,runtime_status,runtime_mode FROM skill_versions WHERE skill_version_id=%s",
                            (refs["skill_version_id"],))
        if not version or not version["is_published"] or (version["runtime_mode"] == "deep_agent" and version["runtime_status"] != "ready"):
            raise ContentReleaseError("general_skill_managed_version_not_ready")


def _check_general_upgrade(conn: Any, manifest: Mapping[str, Any], asset: Mapping[str, Any], payload: dict,
                           managed: Mapping[str, Any] | None) -> None:
    _general_source_identity(manifest, asset)  # Validate even on an empty target.
    if not managed:
        collision = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code=%s OR skill_name=%s",
                              (payload["skill"]["skill_code"], payload["skill"]["skill_name"]))
        if collision:
            raise ContentReleaseError("unmanaged_asset_key_collision")
        # A different code/name must not evade an already recorded source identity.
        for row in fetch_all(conn, "SELECT target_refs_json FROM content_managed_assets WHERE target_environment_key=%s",
                             (manifest["target_environment_key"],)):
            if (loads_json(row["target_refs_json"], {}) or {}).get("source_identity") == _general_source_identity(manifest, asset):
                raise ContentReleaseError("general_skill_source_collision")
        for row in fetch_all(conn, "SELECT authoring_meta_json FROM skill_versions WHERE source_type='content_release'"):
            meta = loads_json(row["authoring_meta_json"], {}) or {}
            if (meta.get("content_release") or {}).get("source_identity") == _general_source_identity(manifest, asset):
                raise ContentReleaseError("general_skill_source_collision")
        return
    refs = loads_json(managed.get("target_refs_json"), {}) or {}
    if refs.get("source_identity") != _general_source_identity(manifest, asset):
        raise ContentReleaseError("general_skill_source_identity_mismatch")
    _check_general_target(conn, {"content_hash": managed["current_content_hash"]}, refs, published=True)
    from app.services.general_skill_release_codec import project_general_skill_content
    old = project_general_skill_content(refs["source_payload"])
    new = project_general_skill_content(payload)
    old_docs = [d for d in old["dependencies"] if d["family"] == "uploaded_knowledge"]
    new_docs = [d for d in new["dependencies"] if d["family"] == "uploaded_knowledge"]
    # The v1 general closure supports only reference bindings. New membership
    # is staged on the imported candidate and becomes live in publish_version.
    from app.services.skill_reference_scope_service import supports_trial
    if not supports_trial(payload['version']):
        old_active = {b['asset_key'] for b in old['bindings'] if b['enabled']}
        new_active = {b['asset_key'] for b in new['bindings'] if b['enabled']}
        if old_active != new_active or [d for d in old_docs if d['asset_key'] in old_active] != [d for d in new_docs if d['asset_key'] in new_active]:
            raise ContentReleaseError('general_skill_reference_change_runtime_unsupported')
    _check_general_metadata_upgrade(conn, old["skill"], new["skill"], refs["skill_id"])
    if fetch_one(conn, "SELECT 1 FROM general_runs WHERE skill_id=%s AND status IN ('queued','running','pending') LIMIT 1",
                 (refs["skill_id"],)):
        raise ContentReleaseError("general_skill_active_run")


def _check_general_metadata_upgrade(conn: Any, old: Mapping, new: Mapping, skill_id: str) -> None:
    from app.services.general_skill_release_codec import check_general_skill_metadata_upgrade
    check_general_skill_metadata_upgrade(old, new)
    _check_general_name_collision(conn, new, skill_id)


def _check_general_name_collision(conn: Any, skill: Mapping, skill_id: str) -> None:
    if fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_name=%s AND skill_id<>%s LIMIT 1",
                 (skill["skill_name"], skill_id)):
        raise ContentReleaseError("general_skill_upgrade_name_collision")


def _update_general_display_metadata(conn: Any, skill: Mapping, skill_id: str, actor: str) -> None:
    _check_general_name_collision(conn, skill, skill_id)
    conn.execute("UPDATE skills SET skill_name=%s,updated_by=%s,updated_at=%s WHERE skill_id=%s",
                 (skill["skill_name"], actor, utc_now_iso(), skill_id))


def _check_general_batch_upgrade(conn: Any, manifest: Mapping, asset: Mapping, payload: dict,
                                 managed: Mapping | None, *, check_dependencies: bool = True) -> None:
    from app.services.general_skill_release_codec import project_general_batch_content
    identity = _general_source_identity(manifest, asset)
    new = project_general_batch_content(payload)
    if not managed:
        if fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code=%s OR skill_name=%s",
                     (new["skill"]["skill_code"], new["skill"]["skill_name"])):
            raise ContentReleaseError("unmanaged_asset_key_collision")
        return
    refs = loads_json(managed["target_refs_json"], {}) or {}
    if refs.get("source_identity") != identity:
        raise ContentReleaseError("general_skill_source_identity_mismatch")
    _check_general_batch_target(conn, {"content_hash": managed["current_content_hash"]}, refs,
                                published=True, check_dependencies=check_dependencies)
    old = project_general_batch_content(refs["source_payload"])
    _check_general_metadata_upgrade(conn, old["skill"], new["skill"], refs["skill_id"])
    if fetch_one(conn, "SELECT 1 FROM general_runs WHERE skill_id=%s AND status IN ('queued','running','pending') LIMIT 1",
                 (refs["skill_id"],)):
        raise ContentReleaseError("general_skill_active_run")


def _check_general_knowledge_refs(conn: Any, refs: Mapping[str, Any]) -> None:
    row = fetch_one(conn, """SELECT d.*,f.stored_path,f.storage_backend,f.storage_key,f.file_sha256,f.lifecycle_status AS file_lifecycle,
        f.visibility_scope AS file_scope FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
        WHERE d.doc_id=%s AND f.file_id=%s""", (refs.get("kb_doc_id"), refs.get("file_id")))
    if not row or row["file_lifecycle"] != "active" or row["file_scope"] != "system" or row["visibility_scope"] != "system" or row["kb_tier"] != "system" or row.get("archived_at"):
        raise ContentReleaseError("general_knowledge_target_permission_drift")
    metadata = refs["knowledge_metadata"]
    try:
        path = require_local_path(row)
    except (OSError, ValueError) as exc:
        raise ContentReleaseError("general_knowledge_target_file_drift") from exc
    if not path.is_file() or path.is_symlink() or sha256_file(path) != refs["source_sha256"] or str(row["file_sha256"]).removeprefix("sha256:") != refs["source_sha256"][7:]:
        raise ContentReleaseError("general_knowledge_target_file_drift")
    if any(str(row.get(k) or "") != str(metadata.get(k) or "") for k in ("doc_title", "doc_type", "version_label", "effective_date")):
        raise ContentReleaseError("general_knowledge_target_metadata_drift")


def _general_document_candidate(conn: Any, metadata: Mapping[str, Any], created_by: str) -> dict | None:
    """Only system-scoped docs can back a system skill; personal files stay private."""
    candidates = fetch_all(conn, """SELECT d.*,f.file_id,f.file_sha256,f.stored_path,f.storage_backend,f.storage_key,f.original_name,
        f.visibility_scope AS file_scope,f.owner_user_id AS file_owner,f.lifecycle_status AS file_lifecycle
        FROM files f LEFT JOIN kb_documents d ON d.source_file_id=f.file_id
        WHERE f.file_sha256=%s ORDER BY f.file_id,d.doc_id""", (str(metadata["source_sha256"]).removeprefix("sha256:"),))
    matching = []
    for row in candidates:
        if row.get("file_lifecycle") != "active":
            continue
        if row.get("file_scope") != "system":
            # Reusing a personal original would grant it system visibility through
            # KB. Leave it untouched and register separate system-owned bytes.
            continue
        try:
            path = require_local_path(row)
        except (OSError, ValueError) as exc:
            raise ContentReleaseError("general_knowledge_file_unreadable") from exc
        if not path.is_file() or path.is_symlink() or sha256_file(path) != metadata["source_sha256"]:
            raise ContentReleaseError("general_knowledge_file_unreadable")
        if not row.get("doc_id"):
            matching.append(row)
            continue
        if row.get("visibility_scope") != "system" or row.get("kb_tier") != "system" or row.get("archived_at"):
            continue
        if any(str(row.get(k) or "") != str(metadata.get(k) or "") for k in
               ("doc_title", "doc_type", "version_label", "effective_date")):
            continue
        matching.append(row)
    docs = [r for r in matching if r.get("doc_id")]
    if len(docs) > 1:
        raise ContentReleaseError("general_knowledge_reuse_ambiguous", detail=dumps_json({"candidate_doc_ids": [d["doc_id"] for d in docs]}))
    if docs:
        if docs[0].get("index_status") == "failed" or docs[0].get("availability_state") == "failed":
            if REJECT_CODE in (loads_json(docs[0].get("ingest_warning_codes_json"), []) or []):
                raise _ocr_rejection_error()
            raise ContentReleaseError("content_kb_index_failed")
        return docs[0]
    return matching[0] if matching else None


def _package_configuration_conflict(package_config, version):
    """Return the first skill.pkg.json key that contradicts the version row, else None."""
    for key, value in package_config.items():
        if key not in version:
            continue
        expected = version[key]
        if key == 'output_schema' and isinstance(value, dict) and isinstance(expected, dict) \
                and 'skill_meta' not in value and not (expected.get('skill_meta') or {}).get('declared_patterns'):
            # skill_meta is host projection metadata (computed at version
            # creation or export), never a package declaration; same rule as
            # version_declarations. Author-declared patterns still compare.
            expected = {k: v for k, v in expected.items() if k != 'skill_meta'}
        if key == 'pack_format' and expected == 'native_json' and value == 'deep_agent_bundle':
            # create_skill_version writes native_json for revised versions of a
            # deep_agent_bundle package; it is a default, not a format claim.
            # Every other pairing still compares.
            continue
        if value != expected:
            return key
    return None


def _materialize_general_skill(conn: Any, *, deployment_id: str, item: Mapping[str, Any], asset: Mapping[str, Any],
        manifest: Mapping[str, Any], staging_root: Path, created_by: str, managed: Mapping[str, Any] | None,
        item_refs: list) -> dict:
    from copy import deepcopy
    from app.services.general_skill_release_codec import validate_general_skill_payload, packet_reference_selectors
    from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package
    from app.services.skill_service import create_skill, create_skill_version
    from app.services.skill_package_service import get_skill_package
    payload = _general_payload(staging_root, asset)
    root = _safe_staging_path(staging_root, asset["payload_prefix"]) / "bundle"
    bundle = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    validate_general_skill_payload(payload, asset=asset, manifest_assets=manifest["assets"], bundle_bytes=bundle)
    _check_general_upgrade(conn, manifest, asset, payload, managed)
    docs = {i["asset_key"]: r["kb_doc_id"] for i, r in item_refs if i["family"] == "uploaded_knowledge"}
    document_map = {d["asset_key"]: docs[d["asset_key"]] for d in payload["dependencies"] if d["family"] == "uploaded_knowledge"}
    if len(set(document_map.values())) != len(document_map):
        raise ContentReleaseError("general_skill_binding_duplicate_target")
    skill = deepcopy(payload["skill"])
    version = deepcopy(payload["version"])
    if version["runtime_mode"] == "default" and version["runtime_adapter"] == "prompt":
        # The formal owner infers the legacy default prompt adapter. It is not a
        # selectable new adapter in the catalog; do not introduce a new route.
        version["runtime_adapter"] = None
    meta = version["authoring_meta"]
    # Source file IDs and operations are audit only. Rebuild target facts below.
    has_bundle_assets = 'bundle_assets' in meta
    meta.pop('bundle_assets', None)
    nested_bundle = version.get('authoring_bundle')
    nested_meta = nested_bundle.get('authoring_meta') if isinstance(nested_bundle, dict) else None
    if isinstance(nested_meta, dict):
        has_bundle_assets = has_bundle_assets or 'bundle_assets' in nested_meta
        nested_meta.pop('bundle_assets', None)
    from app.services.general_skill_release_codec import project_form_source
    for target_meta in (meta, nested_meta):
        if isinstance(target_meta, dict) and 'form_source' in target_meta:
            target_meta['form_source'] = project_form_source(target_meta['form_source'])
    for target_meta in (meta, nested_meta):
        if isinstance(target_meta, dict):
            target_meta.pop('reference_basis', None)
            target_meta.pop('published_reference_basis', None)
            for key in ("table_batch_intent", "table_batch_entry"):
                target_meta.pop(key, None)
    release_meta = dict(schema_version="content_release_general_install/v1", deployment_id=deployment_id,
        asset_key=item["asset_key"], source_identity=_general_source_identity(manifest, asset), batch_pending=any(d["family"] == "general_workflow_v2" for d in payload["dependencies"]))
    meta["content_release"] = release_meta
    if "kb_scope" in version["skill_config"]:
        source_map = {d["source_refs"]["doc_id"]: document_map[d["asset_key"]]
                      for d in payload["dependencies"] if d["family"] == "uploaded_knowledge"}
        version["skill_config"]["kb_scope"]["doc_ids"] = [source_map[d] for d in version["skill_config"]["kb_scope"]["doc_ids"]]
    version.update(package_id=None, bundle_root_path=None, version_label="content-" + item["content_hash"][7:23])
    if bundle:
        if "skill.pkg.json" in bundle:
            conflict = _package_configuration_conflict(json.loads(bundle["skill.pkg.json"]), payload["version"])
            if conflict:
                raise ContentReleaseError("general_skill_package_configuration_conflict", detail=conflict)
        imported = import_local_skill_package(conn, owner_user_id=created_by,
            files=[LocalPackageUpload(filename=path, relative_path=path, content=data) for path, data in bundle.items()])
        package = get_skill_package(conn, imported["package_id"], owner_user_id=created_by, is_admin=True, expose_bundle_root_path=True)
        version.update(package_id=imported["package_id"], bundle_root_path=package["bundle_root_path"])
    before = loads_json((managed or {}).get("target_refs_json"), {}) or {}
    skill_id = before.get("skill_id") or create_skill(conn, dict(skill, updated_by=created_by, owner_user_id=created_by, visibility_scope="system"))
    if before.get("skill_id"):
        _update_general_display_metadata(conn, skill, skill_id, created_by)
    try:
        version_id = create_skill_version(conn, skill_id, version, caller_is_admin=True, caller_user_id=created_by,
            content_release_metadata={"source_ref": f"content_release:{deployment_id}:{item['asset_key']}"})
    except Exception as exc:
        raise ContentReleaseError("general_skill_version_create_failed", detail=dumps_json({
            "install_stage": "package_materialized", "package_id": version["package_id"],
            "bundle_root_path": version.get("bundle_root_path"), "cause": str(exc)})) from exc
    if has_bundle_assets:
        from app.services.authoring_bundle_asset_service import rebuild_imported_bundle_assets, verify_result_bundle
        target_assets = rebuild_imported_bundle_assets(Path(version['bundle_root_path']).resolve(),
            skill_id=skill_id, version_id=version_id)
        verify_result_bundle(Path(version['bundle_root_path']).resolve(), target_assets)
        meta['bundle_assets'] = target_assets
        conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                     (dumps_json(meta), version_id))
        if isinstance(nested_meta, dict):
            nested_meta['bundle_assets'] = target_assets
            conn.execute('UPDATE skill_versions SET authoring_bundle_json=%s WHERE skill_version_id=%s',
                         (dumps_json(version['authoring_bundle']), version_id))
    return dict(skill_id=skill_id, skill_version_id=version_id, package_id=version["package_id"],
        source_identity=_general_source_identity(manifest, asset), source_payload=payload,
        document_map=document_map, release_metadata=release_meta, content_projection_hash=item["content_hash"],
        owned_by_deployment=before.get("owned_by_deployment", True), reused=False,
        source_version_id=(asset.get("source_identity") or {}).get("skill_version_id"),
        before_refs={k: before[k] for k in ("skill_id", "skill_version_id", "package_id", "content_projection_hash") if k in before},
        install_stage="version_saved", owner_user_id=created_by,
        packet_references_pending=bool(packet_reference_selectors(version)))


def _rebuild_general_skill_kb_bindings(conn: Any, *, deployment_id: str, generation: int, owner_token: str, item_refs: list) -> None:
    from app.services import skill_reference_scope_service as references
    for item, refs in item_refs:
        if item["family"] != "general_skill":
            continue
        if refs.get('unchanged'):
            continue
        _renew_content_install_lease_or_raise(conn, deployment_id, generation=generation, owner_token=owner_token)
        expected = []
        for binding in refs["source_payload"]["bindings"]:
            doc_id = refs["document_map"][binding["asset_key"]]
            values = dict(binding_role=binding["role"], binding_scope=binding["scope"], enabled=binding["enabled"], priority=binding["priority"])
            if values.pop('binding_role') != 'reference':
                raise ContentReleaseError('general_skill_binding_unsupported')
            expected.append(references.member(conn, doc_id, **values))
        fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (refs['skill_id'],))
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s FOR UPDATE', (refs['skill_version_id'],))
        value = references.meta(version)
        if references.candidate(version) is None:
            base = references.baseline(conn, refs['skill_id'])
            members = references.canonical(expected)
            child_scope = references.uses_child_reference_scope(version)
            if child_scope or (not references.supports_trial(version) and base['version_id'] is None and any(m['enabled'] for m in members)):
                # Keep the original first-install wiring for runtimes outside
                # the candidate tool track. No published object exists yet.
                from app.services.kb_service import bind_existing_doc
                for m in members:
                    stored = fetch_one(conn, 'SELECT * FROM skill_kb_bindings WHERE skill_id=%s AND doc_id=%s', (refs['skill_id'],m['doc_id']))
                    if not stored:
                        bind_existing_doc(conn,refs['skill_id'],m['doc_id'],**{k:m[k] for k in ('binding_scope','binding_role','enabled','priority')})
                    elif child_scope and any(stored[k] != m[k] for k in ('binding_scope','binding_role','enabled','priority')):
                        raise ContentReleaseError('general_skill_binding_semantics_conflict')
                if not child_scope:
                    base = references.baseline(conn, refs['skill_id'])
            if not child_scope:
                value['reference_basis'] = dict(schema_version=references.SCHEMA, members=members, hash=references.scope_hash(members),
                    baseline=base, source=dict(kind='content_release', deployment_id=deployment_id, asset_key=item['asset_key'], pending_readiness=True))
                conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                    (dumps_json(value), refs['skill_version_id']))
            refs['restore_anchor'] = dict(deployment_id=deployment_id, skill_id=refs['skill_id'], version_id=base['version_id'],
                members=base['members'], hash=base['hash'])
        _check_general_target(conn, item, refs)
        refs.update(install_stage="content_verified")
        conn.execute("""UPDATE content_deployment_items SET target_refs_json=%s
            WHERE import_id=%s AND asset_key=%s AND job_generation=%s AND job_id=%s""",
            (dumps_json(refs), deployment_id, item["asset_key"], generation, owner_token))
        conn.commit()


def _materialize_kb_source(
    conn: Any,
    *,
    source_path: Path,
    original_name: str,
    doc_title: str,
    doc_type: str,
    version_label: str | None,
    effective_date: str | None,
    created_by: str,
) -> dict[str, Any]:
    from app.services.upload_service import create_pending_kb_document, register_copied_file

    file_record = register_copied_file(
        conn,
        source_path=source_path,
        original_name=original_name,
        user_id=created_by,
        source_channel=CONTENT_DEPLOYMENT_SOURCE_CHANNEL,
        visibility_scope="system",
        owner_user_id=created_by,
    )
    doc = create_pending_kb_document(
        conn,
        file_record=file_record,
        doc_type=doc_type,
        version_label=version_label,
        effective_date=effective_date,
        kb_tier="system",
    )
    conn.execute(
        "UPDATE kb_documents SET doc_title=%s WHERE doc_id=%s",
        (doc_title, doc["doc_id"]),
    )
    return {"file_id": file_record["file_id"], "kb_doc_id": doc["doc_id"]}


def _materialize_uploaded_knowledge(
    conn: Any,
    *,
    asset: Mapping[str, Any],
    staging_root: Path,
    created_by: str,
    reuse_existing: bool = False,
) -> dict[str, Any]:
    prefix = str(asset["payload_prefix"])
    asset_root = _safe_staging_path(staging_root, prefix)
    metadata = _read_json_file(asset_root / "asset.json", "uploaded_knowledge_metadata_invalid")
    source_files = [path for path in asset_root.iterdir() if path.is_file() and path.name != "asset.json"]
    if len(source_files) != 1:
        raise ContentReleaseError("uploaded_knowledge_source_file_invalid")
    source = source_files[0]
    if sha256_file(source) != metadata.get("source_sha256"):
        raise ContentReleaseError("uploaded_knowledge_source_hash_mismatch")
    if reuse_existing:
        _validate_general_knowledge_bytes(metadata, source.read_bytes(), asset)
    candidate = _general_document_candidate(conn, metadata, created_by) if reuse_existing else None
    if candidate:
        from app.services.upload_service import create_pending_kb_document
        doc_id = candidate.get("doc_id")
        if not doc_id:
            doc = create_pending_kb_document(conn, file_record={**candidate, "owner_user_id": candidate["file_owner"], "visibility_scope": "system", "source_channel": CONTENT_DEPLOYMENT_SOURCE_CHANNEL},
                doc_type=metadata.get("doc_type") or "other", version_label=metadata.get("version_label"),
                effective_date=metadata.get("effective_date"), kb_tier="system")
            doc_id = doc["doc_id"]
            conn.execute("UPDATE kb_documents SET doc_title=%s WHERE doc_id=%s", (metadata["doc_title"], doc_id))
        return dict(file_id=candidate["file_id"], kb_doc_id=doc_id, reused=True, owned_by_deployment=False,
            source_sha256=metadata["source_sha256"], knowledge_metadata=metadata,
            install_stage="knowledge_registered", retrieval_probe=metadata.get("retrieval_probe") or {},
            ingest_required=not (candidate.get("index_status") == "success" and candidate.get("is_searchable")
                                and candidate.get("availability_state") in {"ready", "ready_with_warnings"}))
    refs = _materialize_kb_source(
        conn,
        source_path=source,
        original_name=str(metadata.get("original_name") or source.name),
        doc_title=str(metadata.get("doc_title") or metadata.get("original_name") or source.name),
        doc_type=str(metadata.get("doc_type") or "other"),
        version_label=metadata.get("version_label"),
        effective_date=metadata.get("effective_date"),
        created_by=created_by,
    )
    refs.update(retrieval_probe=metadata.get("retrieval_probe") or {}, reused=False, owned_by_deployment=True,
                source_sha256=metadata["source_sha256"], knowledge_metadata=metadata,
                install_stage="knowledge_registered", ingest_required=True)
    return refs


def _target_item_id(stable_item_key: str, content_hash: str) -> str:
    return "content_item_" + sha256_uri(f"{stable_item_key}|{content_hash}".encode("utf-8"))[7:39]


def _materialize_distilled_knowledge(
    conn: Any,
    *,
    deployment_id: str,
    item: Mapping[str, Any],
    asset: Mapping[str, Any],
    staging_root: Path,
    created_by: str,
) -> dict[str, Any]:
    prefix = str(asset["payload_prefix"])
    asset_root = _safe_staging_path(staging_root, prefix)
    provenance = _read_json_file(asset_root / "provenance.json", "distilled_provenance_invalid")
    items_payload = _read_json_file(asset_root / "knowledge-items.json", "distilled_items_invalid")
    knowledge_items = items_payload.get("items")
    if not isinstance(knowledge_items, list) or not knowledge_items:
        raise ContentReleaseError("distilled_items_required")
    markdown = asset_root / "portable-knowledge.md"
    if sha256_file(markdown) != provenance.get("portable_markdown_sha256"):
        raise ContentReleaseError("distilled_markdown_hash_mismatch")
    target_document_id = "content_doc_" + uuid.uuid4().hex
    target_collection_id = "content_collection_" + uuid.uuid4().hex
    target_version_id = "content_version_" + uuid.uuid4().hex
    target_manifest_id = "content_manifest_" + sha256_uri(
        f"{deployment_id}|{item['asset_key']}|{item['content_hash']}".encode("utf-8")
    )[7:39]
    now = utc_now_iso()
    collection = provenance.get("collection") if isinstance(provenance.get("collection"), dict) else {}
    conn.execute(
        """INSERT INTO knowledge_item_collections(
             collection_id,collection_name,domain,knowledge_scope,source_batch_id,
             source_summary_json,status,version,content_hash,signed_by,signed_at,stale,
             owner_user_id,created_at,updated_at
           ) VALUES(%s,%s,%s,%s,%s,%s,'signed',%s,%s,%s,NOW(),FALSE,%s,%s,%s)""",
        (
            target_collection_id,
            str(collection.get("collection_name") or provenance.get("title") or item["asset_key"]),
            str(collection.get("domain") or "clinical"),
            str(collection.get("knowledge_scope") or "document_distillation"),
            deployment_id,
            dumps_json({"content_release_asset_key": item["asset_key"]}),
            str(provenance.get("source_identity", {}).get("version_id") or "imported"),
            item["content_hash"],
            created_by,
            created_by,
            now,
            now,
        ),
    )
    conn.execute(
        """INSERT INTO distilled_documents(
             document_id,title,owner_user_id,source_authority,logical_source_key,
             source_document_id,status,created_at,updated_at
           ) VALUES(%s,%s,%s,%s,%s,NULL,'active',%s,%s)""",
        (
            target_document_id,
            str(provenance.get("title") or item["asset_key"]),
            created_by,
            "content_release",
            str(item["asset_key"]),
            now,
            now,
        ),
    )
    conn.execute(
        """INSERT INTO distilled_document_versions(
             version_id,document_id,version_number,parent_version_id,run_id,collection_id,
             source_manifest_id,source_file_sha256,scope_hash,coverage_hash,table_asset_hash,
             distillation_config_hash,collection_content_hash,coverage_complete,
             structure_blocker_count,unsupported_table_count,lifecycle_status,created_by,
             created_at,updated_at,activated_at
           ) VALUES(%s,%s,1,NULL,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,0,0,'current',%s,%s,%s,%s)""",
        (
            target_version_id,
            target_document_id,
            f"content_release:{deployment_id}:{item['asset_key']}",
            target_collection_id,
            target_manifest_id,
            str(collection.get("source_file_sha256") or sha256_uri(markdown.read_bytes())),
            collection.get("scope_hash"),
            collection.get("coverage_hash"),
            collection.get("table_asset_hash"),
            collection.get("distillation_config_hash"),
            item["content_hash"],
            created_by,
            now,
            now,
            now,
        ),
    )
    for source_item in knowledge_items:
        if not isinstance(source_item, dict):
            raise ContentReleaseError("distilled_item_invalid")
        stable_key = str(source_item.get("stable_item_key") or "").strip()
        if not stable_key:
            raise ContentReleaseError("distilled_item_stable_key_required")
        conn.execute(
            """INSERT INTO knowledge_items(
                 item_id,collection_id,source_authority,source_manifest_id,source_record_id,
                 stable_item_key,identity_quality,domain,knowledge_scope,source_doc_type,
                 evidence_capsule_ids_json,item_type,subject_json,claim_text,
                 normalized_payload_json,applicability_json,condition_expression_json,
                 required_facts_json,evidence_grade,alert_level,source_refs_json,
                 source_refs_hash,item_hash,max_execution_class,usage_tags_json,
                 runtime_projection_json,capability_match_json,intended_consumers_json,
                 review_status,reviewer_user_id,reviewed_at,review_note,normalization_status,
                 stale,created_at,updated_at
               ) VALUES(%s,%s,'content_release',%s,%s,%s,'source_record_id',%s,%s,NULL,
                        '[]',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        'approved',%s,NOW(),'content release approved','complete',FALSE,%s,%s)""",
            (
                _target_item_id(stable_key, str(item["content_hash"])),
                target_collection_id,
                target_manifest_id,
                str(source_item.get("item_id") or stable_key),
                stable_key,
                str(collection.get("domain") or "clinical"),
                str(collection.get("knowledge_scope") or "document_distillation"),
                str(source_item.get("item_type") or "other"),
                dumps_json(source_item.get("subject")),
                str(source_item.get("claim_text") or ""),
                dumps_json(source_item.get("normalized_payload")),
                dumps_json(source_item.get("applicability")),
                dumps_json(source_item.get("condition_expression")),
                dumps_json(source_item.get("required_facts")),
                source_item.get("evidence_grade"),
                source_item.get("alert_level"),
                dumps_json(source_item.get("source_refs")),
                source_item.get("source_refs_hash"),
                source_item.get("item_hash"),
                str(source_item.get("max_execution_class") or "support_only"),
                dumps_json(source_item.get("usage_tags")),
                dumps_json(source_item.get("runtime_projection")),
                dumps_json(source_item.get("capability_match")),
                dumps_json(source_item.get("intended_consumers")),
                created_by,
                now,
                now,
            ),
        )
    kb_refs = _materialize_kb_source(
        conn,
        source_path=markdown,
        original_name=f"{target_document_id}.md",
        doc_title=str(provenance.get("title") or item["asset_key"]),
        doc_type="guideline",
        version_label=str(provenance.get("source_identity", {}).get("version_id") or "imported"),
        effective_date=None,
        created_by=created_by,
    )
    return {
        **kb_refs,
        "distilled_document_id": target_document_id,
        "distilled_version_id": target_version_id,
        "collection_id": target_collection_id,
        "retrieval_probe": {"query": str(provenance.get("title") or "")[:160]},
    }


def _set_content_write_fence(conn: Any, *, deployment_id: str, active: bool) -> None:
    payload = {
        "active": bool(active),
        "deployment_id": deployment_id if active else None,
        "updated_at": utc_now_iso(),
    }
    conn.execute(
        """INSERT INTO system_settings(setting_key,setting_value_json,updated_at,updated_by)
           VALUES('content_release_write_fence',%s,%s,'content-release')
           ON CONFLICT(setting_key) DO UPDATE SET
             setting_value_json=EXCLUDED.setting_value_json,
             updated_at=EXCLUDED.updated_at,
             updated_by=EXCLUDED.updated_by""",
        (dumps_json(payload), utc_now_iso()),
    )


def get_content_write_fence(conn: Any) -> dict[str, Any]:
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key='content_release_write_fence'",
    )
    value = loads_json((row or {}).get("setting_value_json"), {}) or {}
    return {
        "active": value.get("active") is True,
        "deployment_id": value.get("deployment_id"),
        "updated_at": value.get("updated_at"),
    }


def _release_content_write_fence_if_owned(conn: Any, deployment_id: str) -> bool:
    row = fetch_one(
        conn,
        """SELECT setting_value_json FROM system_settings
           WHERE setting_key='content_release_write_fence' FOR UPDATE""",
    )
    value = loads_json((row or {}).get("setting_value_json"), {}) or {}
    if value.get("active") is not True or str(value.get("deployment_id") or "") != deployment_id:
        return False
    _set_content_write_fence(conn, deployment_id=deployment_id, active=False)
    return True


def _acquire_content_write_fence(conn: Any, deployment_id: str) -> None:
    conn.execute(
        """INSERT INTO system_settings(setting_key,setting_value_json,updated_at,updated_by)
           VALUES('content_release_write_fence',%s,%s,'content-release')
           ON CONFLICT(setting_key) DO NOTHING""",
        (
            dumps_json({"active": False, "deployment_id": None, "updated_at": utc_now_iso()}),
            utc_now_iso(),
        ),
    )
    row = fetch_one(
        conn,
        """SELECT setting_value_json FROM system_settings
           WHERE setting_key='content_release_write_fence' FOR UPDATE""",
    )
    value = loads_json((row or {}).get("setting_value_json"), {}) or {}
    owner = str(value.get("deployment_id") or "")
    if value.get("active") is True and owner != deployment_id:
        raise ContentReleaseError(
            "content_release_maintenance_busy",
            category="retryable",
            detail=f"另一个内容部署正在维护窗口中: {owner}",
        )
    _set_content_write_fence(conn, deployment_id=deployment_id, active=True)


def _renew_content_install_lease_or_raise(
    conn: Any,
    deployment_id: str,
    *,
    generation: int,
    owner_token: str,
) -> None:
    cursor = conn.execute(
        """UPDATE skill_asset_imports
           SET lease_until=NOW()+(%s * INTERVAL '1 second'),updated_at=%s
           WHERE import_id=%s AND status='installing' AND job_generation=%s AND job_id=%s""",
        (
            CONTENT_INSTALL_LEASE_SECONDS,
            utc_now_iso(),
            deployment_id,
            generation,
            owner_token,
        ),
    )
    if cursor.rowcount != 1:
        raise ContentReleaseError(
            "content_install_owner_lost",
            category="retryable",
            detail="安装租约已由恢复任务或新一代重试接管",
        )


def _mark_content_install_failed(
    conn: Any,
    deployment_id: str,
    error: ContentReleaseError,
    *,
    expected_generation: int | None = None,
    expected_statuses: frozenset[str] | None = None,
) -> bool:
    current = _load_deployment(conn, deployment_id, lock=True)
    if expected_generation is not None and int(current.get("job_generation") or 0) != int(expected_generation):
        return False
    if expected_statuses is not None and str(current.get("status") or "") not in expected_statuses:
        return False
    result = loads_json(current.get("result_json"), {}) or {}
    result["blockers"] = [error.as_dict()]
    # After the step-four publication boundary, an indexing reconciliation
    # failure must not reopen product writes or offer a fresh install generation.
    partial = str(current.get("status") or "") in _VALIDATION_STATES and any(
        (loads_json(item.get("target_refs_json"), {}) or {}).get("publication", {}).get("stage") in {"published", "publish_pending"}
        for item in _items(conn, deployment_id)
    )
    if partial:
        conn.execute("""UPDATE skill_asset_imports SET status='validation_failed',error_code=%s,error_detail=%s,
            result_json=%s,lease_until=NULL,row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
            (error.code, error.detail, dumps_json(result), utc_now_iso(), deployment_id))
        conn.execute("UPDATE content_deployment_items SET lease_until=NULL WHERE import_id=%s", (deployment_id,))
        return True
    released = _release_content_write_fence_if_owned(conn, deployment_id)
    result["maintenance"] = {
        **(result.get("maintenance") or {}),
        "write_fence_active": False,
        "ended_at": utc_now_iso(),
        "ended_reason": error.code,
        "fence_released": released,
    }
    conn.execute(
        """UPDATE skill_asset_imports
           SET status='install_failed',error_code=%s,error_detail=%s,result_json=%s,
               lease_until=NULL,row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
        (error.code, error.detail, dumps_json(result), utc_now_iso(), deployment_id),
    )
    conn.execute(
        "UPDATE content_deployment_items SET lease_until=NULL WHERE import_id=%s",
        (deployment_id,),
    )
    return True


def recover_stale_installing_content_deployment(
    conn: Any,
    deployment_id: str,
    *,
    generation: int,
    owner_token: str,
) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT *, (lease_until IS NULL OR lease_until < NOW()) AS lease_expired
           FROM skill_asset_imports WHERE import_id=%s FOR UPDATE""",
        (deployment_id,),
    )
    if not row or not str(row.get("archive_path") or "").strip():
        return {"deployment_id": deployment_id, "status": "not_found"}
    if int(row.get("job_generation") or 0) != int(generation):
        return {"deployment_id": deployment_id, "status": "stale_generation_ignored"}
    if str(row.get("job_id") or "") != str(owner_token or ""):
        return {"deployment_id": deployment_id, "status": "stale_owner_ignored"}
    if str(row.get("status") or "") != "installing":
        return get_content_deployment(conn, deployment_id)
    if row.get("lease_expired") is not True:
        return {"deployment_id": deployment_id, "status": "lease_active"}
    _mark_content_install_failed(
        conn,
        deployment_id,
        ContentReleaseError(
            "content_install_lease_expired",
            category="retryable",
            detail="安装进程未在租约内完成；维护写栅栏已解除，可重新安装",
        ),
        expected_generation=generation,
        expected_statuses=frozenset({"installing"}),
    )
    return get_content_deployment(conn, deployment_id)


def install_content_deployment(
    conn: Any,
    deployment_id: str,
    *,
    maintenance_confirmed: bool,
    confirmed_removals: list[str] | None = None,
    retained_removals: list[str] | None = None,
    replacements: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    row = _load_deployment(conn, deployment_id, lock=True)
    status = str(row.get("status") or "")
    if row.get("error_code") == REJECT_CODE:
        raise _ocr_rejection_error()
    if status not in {"preflight_passed", "install_failed"}:
        raise ContentReleaseError(
            "content_deployment_install_state_invalid",
            current_state=status,
            target_step=_ui_step(status),
        )
    if not maintenance_confirmed:
        raise ContentReleaseError(
            "maintenance_confirmation_required",
            category="remediation_required",
            current_state=status,
            target_step=3,
        )
    result = loads_json(row.get("result_json"), {}) or {}
    backup = (result.get("preflight") or {}).get("backup_receipt")
    current = fetch_one(
        conn,
        "SELECT import_id FROM skill_asset_imports WHERE target_environment_key=%s AND is_current IS TRUE",
        (row["target_environment_key"],),
    )
    if current and not isinstance(backup, dict):
        raise ContentReleaseError("verified_backup_receipt_required", category="remediation_required")

    if any(a.get("family") == "general_skill" for a in (result.get("manifest") or {}).get("assets", [])):
        archive_manifest = validate_content_archive(Path(str(row["archive_path"]))).manifest
        _check_general_install_plan(conn, archive_manifest, Path(str(row["archive_path"])), str(row.get("created_by") or "system"), deployment_id)
    decisions, _, _ = _check_target_decisions(
        conn, row, confirmed_removals=confirmed_removals, retained_removals=retained_removals, replacements=replacements)
    result["target_decisions"] = decisions
    generation = int(row.get("job_generation") or 0) + 1
    job_id = f"content-install:{deployment_id}:{generation}"
    _acquire_content_write_fence(conn, deployment_id)
    result["maintenance"] = {
        "required_from_step": 3,
        "operator_confirmation_required": True,
        "confirmed_at": utc_now_iso(),
        "write_fence_active": True,
    }
    conn.execute(
        """UPDATE skill_asset_imports
           SET status='installing',job_generation=%s,job_id=%s,
               lease_until=NOW()+(%s * INTERVAL '1 second'),result_json=%s,
               error_code=NULL,error_detail=NULL,row_version=row_version+1,updated_at=%s
           WHERE import_id=%s""",
        (
            generation,
            job_id,
            CONTENT_INSTALL_LEASE_SECONDS,
            dumps_json(result),
            utc_now_iso(),
            deployment_id,
        ),
    )
    conn.execute(
        """UPDATE content_deployment_items
           SET job_generation=%s,job_id=%s,attempt_count=attempt_count+1,
               lease_until=NOW()+(%s * INTERVAL '1 second'),error_code=NULL,
               error_detail=NULL,row_version=row_version+1,updated_at=%s
           WHERE import_id=%s""",
        (generation, job_id, CONTENT_INSTALL_LEASE_SECONDS, utc_now_iso(), deployment_id),
    )
    conn.commit()

    root = Path(str(row["archive_path"])).resolve(strict=True).parent
    staging_root = root / "staging" / f"generation-{generation}"
    try:
        extract_validated_content_archive(Path(str(row["archive_path"])), staging_root)
        manifest = _read_json_file(staging_root / "manifest.json", "staged_manifest_invalid")
        if manifest.get("manifest_hash") != row.get("manifest_hash"):
            raise ContentReleaseError("staged_manifest_hash_mismatch")
        pending_kb: list[tuple[Mapping[str, Any], dict[str, Any]]] = []
        item_refs: list[tuple[Mapping[str, Any], dict[str, Any]]] = []
        knowledge_items_present = False
        ordered_items = sorted(_items(conn, deployment_id), key=lambda i: 0 if i["asset_type"] == "knowledge" else 2 if i["family"] == "general_workflow_v2" else 1)
        general_package = any(i["family"] == "general_skill" for i in ordered_items)
        result["install_plan"] = {"asset_order": [i["asset_key"] for i in ordered_items], "batch_preparation": "deferred_until_publish" if general_package else None}
        conn.execute("UPDATE skill_asset_imports SET result_json=%s WHERE import_id=%s AND job_generation=%s", (dumps_json(result), deployment_id, generation))
        for item in ordered_items:
            # This conditional UPDATE both proves generation/owner and holds the
            # header row lock until the item refs commit. A lease reaper that
            # won the race makes this generation exit without writing.
            _renew_content_install_lease_or_raise(
                conn,
                deployment_id,
                generation=generation,
                owner_token=job_id,
            )
            asset = _manifest_asset(manifest, item)
            staged_refs = loads_json(item.get("target_refs_json"), {}) or {}
            managed = fetch_one(
                conn,
                """SELECT * FROM content_managed_assets
                   WHERE target_environment_key=%s AND asset_type=%s AND asset_key=%s""",
                (row["target_environment_key"], item["asset_type"], item["asset_key"]),
            )
            if general_package and item["family"] == "general_workflow_v2" and any(a["family"] == "general_skill" and a["asset_key"] in asset.get("dependencies", []) for a in manifest["assets"]):
                refs = dict(install_stage="awaiting_single_publish", source_identity=_general_source_identity(manifest, asset),
                            content_projection_hash=item["content_hash"], owned_by_deployment=False)
                conn.execute("UPDATE content_deployment_items SET status='validation_required',target_refs_json=%s WHERE import_id=%s AND asset_key=%s AND job_generation=%s AND job_id=%s",
                             (dumps_json(refs), deployment_id, item["asset_key"], generation, job_id))
                conn.commit()
                continue
            if staged_refs:
                if not _staged_target_refs_exist(conn, item, staged_refs):
                    raise ContentReleaseError("staged_asset_drift")
                refs = dict(staged_refs)
                unchanged = bool(refs.get("unchanged"))
            elif managed and managed.get("current_content_hash") == item.get("content_hash"):
                unchanged = True
                refs = loads_json(managed.get("target_refs_json"), {}) or {}
                # Managed refs describe the target, not this deployment's writes.
                refs.pop("publication", None)
            else:
                unchanged = False
            if not staged_refs and not unchanged and item["family"] == "general_skill":
                refs = _materialize_general_skill(conn, deployment_id=deployment_id, item=item, asset=asset,
                    manifest=manifest, staging_root=staging_root, created_by=str(row.get("created_by") or "system"),
                    managed=managed, item_refs=item_refs)
            elif not staged_refs and not unchanged and item["family"] == "general_workflow_v2":
                refs = _materialize_workflow_v2(
                    conn,
                    deployment_id=deployment_id,
                    item=item,
                    asset=asset,
                    staging_root=staging_root,
                    created_by=str(row.get("created_by") or "system"),
                    managed=managed,
                )
            elif not staged_refs and not unchanged and item["family"] == "uploaded_knowledge":
                refs = _materialize_uploaded_knowledge(
                    conn,
                    asset=asset,
                    staging_root=staging_root,
                    created_by=str(row.get("created_by") or "system"),
                    reuse_existing=general_package,
                )
            elif not staged_refs and not unchanged and item["family"] == "distilled_knowledge":
                refs = _materialize_distilled_knowledge(
                    conn,
                    deployment_id=deployment_id,
                    item=item,
                    asset=asset,
                    staging_root=staging_root,
                    created_by=str(row.get("created_by") or "system"),
                )
            elif not staged_refs and not unchanged:
                raise ContentReleaseError("unsupported_asset_family")
            refs["unchanged"] = unchanged
            is_knowledge = item["family"] in {"uploaded_knowledge", "distilled_knowledge"}
            knowledge_items_present = knowledge_items_present or is_knowledge
            next_item_status = "indexing" if is_knowledge else "validation_required"
            item_update = conn.execute(
                """UPDATE content_deployment_items
                   SET status=%s,target_refs_json=%s,error_code=NULL,error_detail=NULL,
                       lease_until=NOW()+(%s * INTERVAL '1 second'),
                       row_version=row_version+1,updated_at=%s
                   WHERE import_id=%s AND asset_type=%s AND asset_key=%s
                     AND job_generation=%s AND job_id=%s""",
                (
                    next_item_status,
                    dumps_json(refs),
                    CONTENT_INSTALL_LEASE_SECONDS,
                    utc_now_iso(),
                    deployment_id,
                    item["asset_type"],
                    item["asset_key"],
                    generation,
                    job_id,
                ),
            )
            if item_update.rowcount != 1:
                raise ContentReleaseError(
                    "content_install_owner_lost",
                    category="retryable",
                    detail="资产安装结果属于已失效的 generation",
                )
            if next_item_status == "indexing" and not unchanged and refs.get("ingest_required", True):
                pending_kb.append((item, refs))
            item_refs.append((item, refs))
            conn.commit()
        _rebuild_general_skill_kb_bindings(conn, deployment_id=deployment_id, generation=generation, owner_token=job_id, item_refs=item_refs)
        final_update = conn.execute(
            """UPDATE skill_asset_imports
               SET status=%s,lease_until=NULL,row_version=row_version+1,updated_at=%s
               WHERE import_id=%s AND status='installing' AND job_generation=%s AND job_id=%s""",
            (
                "indexing" if knowledge_items_present else "validation_required",
                utc_now_iso(),
                deployment_id,
                generation,
                job_id,
            ),
        )
        if final_update.rowcount != 1:
            raise ContentReleaseError(
                "content_install_owner_lost",
                category="retryable",
                detail="安装终态属于已失效的 generation",
            )
        conn.execute(
            """UPDATE content_deployment_items SET lease_until=NULL
               WHERE import_id=%s AND job_generation=%s AND job_id=%s""",
            (deployment_id, generation, job_id),
        )
        conn.commit()
        from app.services.kb_service import enqueue_canonical_ingest

        for item, refs in pending_kb:
            try:
                ingest = enqueue_canonical_ingest(
                    conn,
                    doc_id=str(refs["kb_doc_id"]),
                    operation_kind="ensure",
                    created_by=f"content_release:{deployment_id}:{generation}:{item['asset_key']}",
                    job_action="parse",
                )
            except Exception as exc:
                raise ContentReleaseError("content_kb_enqueue_failed", detail=str(exc)) from exc
            # Bind the probe to this task, not to possibly older searchable data.
            # A paused enqueue has no request yet and must remain waiting.
            refs["ingest_request_id"] = str(ingest.get("request_id") or "").strip() or None
            saved = conn.execute(
                """UPDATE content_deployment_items
                   SET target_refs_json=%s,row_version=row_version+1,updated_at=%s
                   WHERE import_id=%s AND asset_type=%s AND asset_key=%s
                     AND job_generation=%s AND job_id=%s""",
                (dumps_json(refs), utc_now_iso(), deployment_id, item["asset_type"],
                 item["asset_key"], generation, job_id),
            )
            if saved.rowcount != 1:
                raise ContentReleaseError("content_install_owner_lost", category="retryable")
            conn.commit()
        if knowledge_items_present:
            try:
                from arq.constants import default_queue_name
                from app.services.kb_service import _sync_enqueue

                reconcile_job_id = f"content-reconcile:{deployment_id}:{generation}"
                conn.execute(
                    """UPDATE skill_asset_imports
                       SET job_id=%s,lease_until=NULL,row_version=row_version+1,updated_at=%s
                       WHERE import_id=%s AND job_generation=%s""",
                    (reconcile_job_id, utc_now_iso(), deployment_id, generation),
                )
                conn.execute(
                    """UPDATE content_deployment_items
                       SET job_id=%s,lease_until=NULL,row_version=row_version+1,updated_at=%s
                       WHERE import_id=%s AND job_generation=%s""",
                    (reconcile_job_id, utc_now_iso(), deployment_id, generation),
                )
                conn.commit()
                _sync_enqueue(
                    "reconcile_content_deployment_job",
                    deployment_id,
                    generation,
                    _job_id=reconcile_job_id,
                    _queue_name=default_queue_name,
                )
            except Exception as exc:
                raise ContentReleaseError("content_reconcile_enqueue_failed", detail=str(exc)) from exc
    except Exception as exc:
        error = exc if isinstance(exc, ContentReleaseError) else ContentReleaseError("content_install_failed", detail=str(exc))
        conn.rollback()
        if error.code == "content_install_owner_lost":
            return get_content_deployment(conn, deployment_id)
        _mark_content_install_failed(
            conn,
            deployment_id,
            error,
            expected_generation=generation,
            expected_statuses=frozenset({"installing", "indexing", "validation_required"}),
        )
        conn.commit()
    return get_content_deployment(conn, deployment_id)


def _restore_packet_reference_sources(conn: Any, version: dict, refs: Mapping[str, Any]) -> None:
    """Invert only a saved, byte-verified relocation, never hide target edits.

    The imported package keeps its existing content identity. A fresh export
    reads target raw originals and may correctly have a different content hash.
    """
    from copy import deepcopy
    from app.services.general_skill_release_codec import packet_reference_selectors, validate_reference_texts
    from app.services.content_reference_relocation import read_confirmed_reference_texts
    payload = refs['source_payload']
    if 'reference_texts' not in payload or refs.get('packet_references_pending'):
        return
    validate_reference_texts(payload['version'], payload['reference_texts'])
    sources = packet_reference_selectors(payload['version'])
    targets = packet_reference_selectors(version)
    expected = refs.get('packet_reference_targets') or {}
    required = {s['confirmed_scope']['scope_hash'] for s in sources if s.get('confirmed_scope') is not None}
    if len(sources) != len(targets) or set(expected) != required:
        raise ContentReleaseError('general_skill_reference_target_drift')
    docs = {d['source_refs']['doc_id']: refs['document_map'][d['asset_key']]
            for d in payload['dependencies'] if d['family'] == 'uploaded_knowledge'}
    checked = set()
    for source, target in zip(sources, targets):
        if target['doc_id'] != docs[source['doc_id']]:
            raise ContentReleaseError('general_skill_reference_target_drift')
        scope = source.get('confirmed_scope')
        if scope is None:
            if target.get('confirmed_scope') is not None:
                raise ContentReleaseError('general_skill_reference_target_drift')
            continue
        key = scope['scope_hash']
        if target.get('confirmed_scope') != expected[key]:
            raise ContentReleaseError('general_skill_reference_target_drift')
        if key not in checked:
            read_confirmed_reference_texts(conn, target['confirmed_scope'])
            checked.add(key)
        target['confirmed_scope'] = deepcopy(scope)


def _relocate_normalized_scope(conn: Any, scope: dict, exact: Any, units: list, hits: dict, source_texts: dict) -> dict:
    from app.services import authoring_reference_scope as owner
    from app.services.content_reference_relocation import normalize_reference_text
    from app.services.per_check_packet_contract import digest
    spans = scope['ranges']
    if (not isinstance(source_texts, dict) or set(source_texts) != {r['chunk_id'] for r in spans}
            or any(not isinstance(source_texts[r['chunk_id']], str) or r['start'] != 0
                   or r['end'] != len(source_texts[r['chunk_id']])
                   or r['text_hash'] != owner.text_hash(source_texts[r['chunk_id']]) for r in spans)):
        raise ContentReleaseError('general_skill_reference_source_text_invalid')
    # Only same-page source units can merge: a multi-page concatenation loses
    # internal page boundaries and cannot prove each original stayed within ±1.
    # Gaps and clause boundaries must not admit unconfirmed text either.
    clause_by_chunk = {cid: index for index, c in enumerate(scope.get('clauses') or []) for cid in c['chunk_ids']}
    groups = []
    for span in spans:
        if (not groups or span['order'] != groups[-1][-1]['order'] + 1
                or span['page_no'] != groups[-1][-1]['page_no']
                or clause_by_chunk.get(span['chunk_id']) != clause_by_chunk.get(groups[-1][-1]['chunk_id'])):
            groups.append([])
        groups[-1].append(span)
    mapped, selected, used, normalized = {}, [], set(), {}
    for group in groups:
        wanted = normalize_reference_text(''.join(source_texts[r['chunk_id']] for r in group))
        if not wanted:
            raise ContentReleaseError('general_skill_reference_range_invalid')
        low, high = group[0]['page_no']-1, group[0]['page_no']+1
        candidates = []
        for start, first in enumerate(units):
            if not low <= first['page_no'] <= high:
                continue
            texts = []
            for end in range(start, len(units)):
                unit = units[end]
                hit = hits.get(unit['kb_chunk_id'])
                if hit is None or not low <= unit['page_no'] <= high:
                    break
                texts.append(hit['text'])
                key = start, end
                if key not in normalized:
                    normalized[key] = normalize_reference_text(''.join(texts))
                if normalized[key] == wanted:
                    candidates.append((start, end))
        if not candidates:
            raise ContentReleaseError('general_skill_reference_range_not_found')
        if len(candidates) != 1:
            raise ContentReleaseError('general_skill_reference_range_ambiguous')
        start, end = candidates[0]
        target_ids = [u['kb_chunk_id'] for u in units[start:end+1]]
        if used.intersection(target_ids) or (selected and selected[-1]['order'] >= start):
            raise ContentReleaseError('general_skill_reference_range_ambiguous')
        used.update(target_ids)
        for span in group:
            mapped[span['chunk_id']] = target_ids
        for order in range(start, end+1):
            unit = units[order]
            text = hits[unit['kb_chunk_id']]['text']
            if not text or not unit.get('source_unit_id'):
                raise ContentReleaseError('general_skill_reference_range_invalid')
            selected.append(dict(chunk_id=unit['kb_chunk_id'], unit_id=unit['source_unit_id'],
                page_no=unit['page_no'], order=order, start=0, end=len(text), text_hash=owner.text_hash(text)))
    pages = {r['chunk_id']:r['page_no'] for r in selected}
    clauses = None
    if scope.get('clauses') is not None:
        clauses = []
        for clause in scope['clauses']:
            ids = list(dict.fromkeys(cid for source_id in clause['chunk_ids'] for cid in mapped[source_id]))
            clauses.append(dict(clause, chunk_ids=ids, pages=sorted({pages[cid] for cid in ids})))
    target = owner.freeze(owner.document_identity(conn, exact), selected, scope['title'], clauses=clauses)
    if clauses is None:
        target['clauses'] = None
        target['scope_hash'] = digest({k:v for k,v in target.items() if k != 'scope_hash'})
    owner.validate_current(conn, exact, target, units)
    return target


def _relocate_confirmed_scope(conn: Any, scope: dict, exact: Any, units: list, hits: dict, *, source_texts: dict | None = None) -> dict:
    from app.services import authoring_reference_scope as owner
    from app.services.per_check_packet_contract import ConfirmedReferenceScope, digest
    ConfirmedReferenceScope.model_validate(scope)
    if source_texts is not None:
        return _relocate_normalized_scope(conn, scope, exact, units, hits, source_texts)
    by_hash: dict[str, list] = {}
    for order, unit in enumerate(units):
        hit = hits.get(unit['kb_chunk_id'])
        if hit is not None:
            by_hash.setdefault(owner.text_hash(hit['text']), []).append((order, unit, hit['text']))
    ranges, mapped = [], {}
    for span in scope['ranges']:
        candidates = by_hash.get(span['text_hash'], [])
        if not candidates:
            raise ContentReleaseError('general_skill_reference_range_not_found')
        # Equal text may repeat. Stable unit identity, page and canonical order
        # are tie breakers only; never choose the first hit or a fuzzy excerpt.
        for key in ('unit_id', 'page_no', 'order'):
            if len(candidates) == 1:
                break
            matches = [c for c in candidates if
                (c[1]['source_unit_id'] if key == 'unit_id' else c[1]['page_no'] if key == 'page_no' else c[0]) == span[key]]
            if matches:
                candidates = matches
        if len(candidates) != 1:
            raise ContentReleaseError('general_skill_reference_range_ambiguous')
        order, unit, text = candidates[0]
        if span['start'] != 0 or span['end'] != len(text) or not unit.get('source_unit_id'):
            raise ContentReleaseError('general_skill_reference_range_invalid')
        chunk = unit['kb_chunk_id']
        if chunk in mapped.values():
            raise ContentReleaseError('general_skill_reference_range_ambiguous')
        mapped[span['chunk_id']] = chunk
        ranges.append(dict(span, chunk_id=chunk, unit_id=unit['source_unit_id'], page_no=unit['page_no'], order=order))
    pages = {r['chunk_id']: r['page_no'] for r in ranges}
    clauses = None if scope.get('clauses') is None else [dict(c,
        chunk_ids=[mapped[cid] for cid in c['chunk_ids']],
        pages=sorted({pages[mapped[cid]] for cid in c['chunk_ids']})) for c in scope['clauses']]
    target = owner.freeze(owner.document_identity(conn, exact), ranges, scope['title'], clauses=clauses)
    if clauses is None:
        # Preserve an explicitly absent clause declaration as content.
        target['clauses'] = None
        target['scope_hash'] = digest({k:v for k,v in target.items() if k != 'scope_hash'})
    owner.validate_current(conn, exact, target, units)
    return target


def _relocate_general_packet_references(conn: Any, deployment_id: str, generation: int, owner_token: str) -> None:
    from copy import deepcopy
    from app.services.general_skill_release_codec import packet_reference_selectors
    from app.services.document_retrieval_gateway import (
        AuthorizationContext, RequestedScope, resolve_retrieval_scope, open_canonical_children)
    from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children
    for item in _items(conn, deployment_id):
        refs = loads_json(item.get('target_refs_json'), {}) or {}
        if item['family'] != 'general_skill' or not refs.get('packet_references_pending'):
            continue
        _check_general_target(conn, item, refs)
        row = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s FOR UPDATE', (refs['skill_version_id'],))
        version = dict(skill_config=loads_json(row['skill_config_json'], {}), output_schema=loads_json(row['output_schema_json'], {}))
        source_map = {d['source_refs']['doc_id']: refs['document_map'][d['asset_key']]
            for d in refs['source_payload']['dependencies'] if d['family'] == 'uploaded_knowledge'}
        # Prevent a concurrent activation from changing the projection half way
        # through one installation. This transaction also owns the deployment.
        fetch_all(conn, 'SELECT doc_id FROM kb_documents WHERE doc_id=ANY(%s) ORDER BY doc_id FOR SHARE', (list(source_map.values()),))
        resolved = resolve_retrieval_scope(conn,
            AuthorizationContext(kind='content_validation', deployment_id=deployment_id, generation=generation, owner_token=owner_token),
            RequestedScope(requested_doc_ids=tuple(source_map.values())))
        exacts = {e.doc_id: e for e in resolved.canonical_scopes}
        documents, scopes = {}, {}
        for selector in packet_reference_selectors(version):
            source_doc = selector['doc_id']
            if source_doc not in source_map:
                raise ContentReleaseError('general_skill_dependency_reference_missing')
            target_doc = source_map[source_doc]
            scope = selector.get('confirmed_scope')
            if scope is not None:
                exact = exacts.get(target_doc)
                if exact is None:
                    raise ContentReleaseError('general_skill_reference_projection_unavailable')
                if target_doc not in documents:
                    units = ordered_children(conn, exact)
                    hits = []
                    for index in range(0, len(units), 8):
                        hits.extend(open_canonical_children(conn, resolved_scope=resolved, exact_scope=exact,
                            chunk_ids=[u['kb_chunk_id'] for u in units[index:index+8]]))
                    documents[target_doc] = (units, {h['chunk_id']:h for h in hits})
                key = (source_doc, scope['scope_hash'])
                if key not in scopes:
                    units, hits = documents[target_doc]
                    originals = (refs['source_payload'].get('reference_texts') or {}).get(scope['scope_hash'])
                    scopes[key] = _relocate_confirmed_scope(conn, scope, exact, units, hits, source_texts=originals)
                selector['confirmed_scope'] = deepcopy(scopes[key])
            selector['doc_id'] = target_doc
        for policy in (version['skill_config'].get('judgement_policy') or {}).get('checks', {}).values():
            policy['reference_refs'] = [source_map[doc] for doc in policy.get('reference_refs', [])]
        conn.execute('UPDATE skill_versions SET skill_config_json=%s,output_schema_json=%s WHERE skill_version_id=%s',
            (dumps_json(version['skill_config']), dumps_json(version['output_schema']), refs['skill_version_id']))
        refs['packet_references_pending'] = False
        if 'reference_texts' in refs['source_payload']:
            refs['packet_reference_targets'] = {key[1]:value for key,value in scopes.items()}
        _check_general_target(conn, item, refs)
        _save_general_refs(conn, deployment_id, item, refs, generation)


def reconcile_content_deployment(
    conn: Any,
    deployment_id: str,
    *,
    generation: int,
    owner_token: str | None = None,
) -> dict[str, Any]:
    row = _load_deployment(conn, deployment_id, lock=True)
    if int(row.get("job_generation") or 0) != int(generation):
        return {"deployment_id": deployment_id, "status": "stale_generation_ignored"}
    expected_owner = f"content-reconcile:{deployment_id}:{generation}"
    effective_owner = str(owner_token or expected_owner)
    if str(row.get("job_id") or "") != effective_owner:
        return {"deployment_id": deployment_id, "status": "stale_owner_ignored"}
    status = str(row.get("status") or "")
    if status not in {"indexing", "validation_required", "validation_failed", "ready_to_activate"}:
        return get_content_deployment(conn, deployment_id)
    conn.execute(
        """UPDATE skill_asset_imports
           SET lease_until=NOW()+INTERVAL '60 seconds',row_version=row_version+1,updated_at=%s
           WHERE import_id=%s AND job_generation=%s AND job_id=%s""",
        (utc_now_iso(), deployment_id, generation, effective_owner),
    )
    conn.execute(
        """UPDATE content_deployment_items
           SET lease_until=NOW()+INTERVAL '60 seconds',row_version=row_version+1,updated_at=%s
           WHERE import_id=%s AND job_generation=%s AND job_id=%s""",
        (utc_now_iso(), deployment_id, generation, effective_owner),
    )
    failed: ContentReleaseError | None = None
    pending = False
    from app.services.document_retrieval_gateway import (
        MAX_RETRIEVAL_DEADLINE_SECONDS,
        AuthorizationContext,
        RequestedScope,
        search as search_documents,
    )

    for item in _items(conn, deployment_id):
        if item["family"] not in {"uploaded_knowledge", "distilled_knowledge"}:
            continue
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        if refs.get("knowledge_metadata"):
            try:
                _check_general_knowledge_refs(conn, refs)
            except (ContentReleaseError, OSError) as exc:
                failed = exc if isinstance(exc, ContentReleaseError) else ContentReleaseError("general_knowledge_target_file_drift")
                break
        doc = fetch_one(
            conn,
            """SELECT d.doc_id,d.index_status,d.is_searchable,d.availability_state,d.ingest_warning_codes_json,
                      d.active_parse_run_id,d.current_ingest_request_id,
                      r.request_status AS ingest_request_status,
                      r.failure_code AS ingest_failure_code
               FROM kb_documents d
               LEFT JOIN document_ingest_requests r
                 ON r.request_id=COALESCE(%s,d.current_ingest_request_id)
                AND r.source_document_id=d.doc_id
               WHERE d.doc_id=%s""",
            (refs.get("ingest_request_id"), refs.get("kb_doc_id")),
        )
        if not doc:
            failed = ContentReleaseError("content_kb_target_missing")
            break
        unavailable = doc.get("index_status") == "failed" or doc.get("availability_state") == "failed"
        source_rejected = unavailable and REJECT_CODE in (loads_json(doc.get("ingest_warning_codes_json"), []) or [])
        request_id = refs.get("ingest_request_id") or doc.get("current_ingest_request_id")
        if request_id:
            from app.services.document_ingest_contract import REQUEST_FAILED, REQUEST_PARTIAL, REQUEST_SUCCESS

            # Task status and served document identity share one DB snapshot.
            request_status = doc.get("ingest_request_status")
            if request_status == REQUEST_FAILED:
                failed = (_ocr_rejection_error() if doc.get("ingest_failure_code") == REJECT_CODE
                          else ContentReleaseError("content_kb_index_failed", category="retryable"))
                break
            if request_status == REQUEST_PARTIAL:
                # Terminal but not activated (e.g. OCR policy unset): waiting
                # would never end, so report why instead.
                failed = ContentReleaseError(
                    "content_kb_index_not_activated", category="remediation_required",
                    detail=str(doc.get("ingest_failure_code") or ""))
                break
            if request_status != REQUEST_SUCCESS:
                pending = True
                continue
        elif "ingest_request_id" in refs and not source_rejected:
            pending = True
            continue
        if unavailable:
            failed = (_ocr_rejection_error() if source_rejected
                      else ContentReleaseError("content_kb_index_failed", category="retryable"))
            break
        if not (
            str(doc.get("index_status") or "") == "success"
            and bool(doc.get("is_searchable"))
            and str(doc.get("availability_state") or "") in {"ready", "ready_with_warnings"}
        ):
            pending = True
            continue
        probe = refs.get("retrieval_probe") if isinstance(refs.get("retrieval_probe"), dict) else {}
        query = str(probe.get("query") or item["asset_key"]).strip()
        try:
            bundle = search_documents(
                conn,
                query=query,
                authorization_context=AuthorizationContext(
                    kind="content_validation",
                    deployment_id=deployment_id,
                    generation=generation,
                    owner_token=effective_owner,
                ),
                requested_scope=RequestedScope(
                    requested_doc_ids=(str(doc["doc_id"]),),
                ),
                candidate_budget=5,
                context_token_budget=0,
                # The 3.5 s interactive default fails large documents intermittently; an install
                # check is not interactive, so allow what skill runs allow.
                deadline_monotonic=time.monotonic() + MAX_RETRIEVAL_DEADLINE_SECONDS,
            )
            hits = list(bundle.candidates)
        except Exception as exc:
            failed = ContentReleaseError("content_kb_probe_failed", category="retryable", detail=str(exc))
            break
        if not any(str(hit.get("doc_id") or "") == str(doc["doc_id"]) for hit in hits):
            # A hit proves the document is searchable even from a degraded
            # search; a miss only counts when the search itself completed.
            if bundle.trace.get("retrieval_status") != "complete" or bundle.trace.get("deadline_exceeded"):
                failed = ContentReleaseError(
                    "content_kb_probe_failed", category="retryable",
                    detail=f"retrieval_status={bundle.trace.get('retrieval_status')}; "
                           f"deadline_exceeded={bool(bundle.trace.get('deadline_exceeded'))}; "
                           f"deadline_stage={bundle.trace.get('deadline_stage') or 'unknown'}")
            else:
                failed = ContentReleaseError("content_kb_probe_no_match", category="remediation_required")
            break
        proof = {
            "kind": "deterministic_retrieval_probe",
            "query_hash": sha256_uri(query.encode("utf-8")),
            "doc_id": doc["doc_id"],
            "active_parse_run_id": doc.get("active_parse_run_id"),
            "availability_state": doc.get("availability_state"),
            "hit_count": len(hits),
            "retrieval_contract_version": bundle.trace.get("retrieval_contract_version"),
            "authorization_scope_hash": bundle.trace.get("authorization_scope_hash"),
            "retrieval_receipt": bundle.receipt,
            "validated_at": utc_now_iso(),
        }
        conn.execute(
            """UPDATE content_deployment_items
               SET status='validated',proof_refs_json=%s,error_code=NULL,error_detail=NULL,
                   row_version=row_version+1,updated_at=%s
               WHERE import_id=%s AND asset_type=%s AND asset_key=%s AND job_generation=%s""",
            (
                dumps_json(proof),
                utc_now_iso(),
                deployment_id,
                item["asset_type"],
                item["asset_key"],
                generation,
            ),
        )
    if not failed and not pending:
        try:
            # All target projections are now live. Complete packet installation
            # before exposing the validation/trial step, under this generation.
            with conn.transaction():
                _relocate_general_packet_references(conn, deployment_id, generation, effective_owner)
        except (ValueError, OSError) as exc:
            failed = exc if isinstance(exc, ContentReleaseError) else ContentReleaseError(
                'general_skill_reference_relocation_failed', detail=str(exc))
    if failed:
        _mark_content_install_failed(
            conn,
            deployment_id,
            failed,
            expected_generation=generation,
            expected_statuses=frozenset(
                {"indexing", "validation_required", "validation_failed", "ready_to_activate"}
            ),
        )
    elif pending:
        conn.execute(
            """UPDATE skill_asset_imports
               SET status='indexing',lease_until=NOW()+INTERVAL '10 seconds',updated_at=%s
               WHERE import_id=%s""",
            (utc_now_iso(), deployment_id),
        )
    else:
        remaining = fetch_one(
            conn,
            """SELECT COUNT(*) AS n FROM content_deployment_items
               WHERE import_id=%s AND required IS TRUE AND status<>'validated'""",
            (deployment_id,),
        )
        next_status = "ready_to_activate" if int((remaining or {}).get("n") or 0) == 0 else "validation_required"
        conn.execute(
            """UPDATE skill_asset_imports
               SET status=%s,error_code=NULL,error_detail=NULL,lease_until=NULL,
                   row_version=row_version+1,updated_at=%s
               WHERE import_id=%s""",
            (next_status, utc_now_iso(), deployment_id),
        )
        conn.execute(
            "UPDATE content_deployment_items SET lease_until=NULL WHERE import_id=%s",
            (deployment_id,),
        )
    return get_content_deployment(conn, deployment_id)


def _general_material_fingerprint(conn: Any, inputs: dict) -> str:
    """Bind saved inputs and readable target file bytes; never store patient text here."""
    inputs = {k: v for k, v in inputs.items() if k != "_table_review"}
    ids = set(inputs.get("input_files") or [])
    workflow = (inputs.get("options") or {}).get("_workflow_inputs") or {}
    ids.update(v for v in workflow.values() if isinstance(v, str))
    files = []
    for file_id in sorted(ids):
        row = fetch_one(conn, "SELECT file_id,stored_path,storage_backend,storage_key FROM files WHERE file_id=%s", (file_id,))
        if row:
            try:
                files.append(dict(file_id=file_id, sha256=sha256_file(require_local_path(row))))
            except (OSError, TypeError, ValueError) as exc:
                raise ContentReleaseError("general_proof_material_unreadable") from exc
        elif file_id in (inputs.get("input_files") or []):
            raise ContentReleaseError("general_proof_material_missing")
    return sha256_uri(canonical_json_bytes(dict(inputs=inputs, files=files)))


def capture_content_release_run_proof(conn: Any, version: Mapping[str, Any], inputs: dict) -> dict | None:
    """Host launch stamp for only installed content-release versions, not a new gate."""
    meta = loads_json(version.get("authoring_meta_json"), {}) or {}
    release = meta.get("content_release") or {}
    if release.get("schema_version") != "content_release_general_install/v1":
        return None
    item = fetch_one(conn, "SELECT * FROM content_deployment_items WHERE import_id=%s AND asset_key=%s",
                     (release["deployment_id"], release["asset_key"]))
    refs = loads_json((item or {}).get("target_refs_json"), {}) or {}
    if not item or refs.get("skill_version_id") != version.get("skill_version_id"):
        raise ContentReleaseError("general_proof_target_mismatch")
    if item["family"] == "general_skill":
        _check_general_target(conn, item, refs)
    else:
        _check_general_batch_target(conn, item, refs)
    return dict(schema_version="content_release_target_run/v1", deployment_id=release["deployment_id"],
                content_hash=item["content_hash"], material_hash=_general_material_fingerprint(conn, inputs))


def _proof_not_checked_count(value: Any) -> int:
    """Read host coverage ledgers, never infer completion from display text.

    Counts and rows describe the same items, so take their maximum; disjoint
    batch reports are summed. manual_required remains a delivered judgement.
    """
    if not isinstance(value, dict):
        return 0
    completion = value.get("completion") or {}
    if value.get("schema_version") == "check_items/v1":
        return max(
            int((completion.get("counts") or {}).get("not_checked") or 0),
            int(completion.get("host_missing_pairs") or 0),
            sum(i.get("conclusion_code") == "not_checked" or i.get("completion_state") == "not_checked"
                for i in value.get("items", [])))
    if value.get("schema_version") == "check_runner/v1":
        from app.services.check_runner.ledger import TECHNICAL_GAPS
        return max(
            int((completion.get("counts") or {}).get("not_checked") or 0),
            sum(c.get("code") == "not_checked" or c.get("gap") in TECHNICAL_GAPS
                for c in value.get("cells", [])))
    summary = value.get("check_runner_summary") or {}
    return max(
        int((summary.get("cells") or {}).get("not_checked") or 0),
        sum(_proof_not_checked_count(report.get("result")) for report in value.get("reports", [])),
        *(_proof_not_checked_count(value.get(key))
          for key in ("check_items_report", "check_runner_report")))


def _require_checked_run_proof(result: Mapping) -> None:
    count = _proof_not_checked_count(result.get("output_object"))
    if count:
        raise ContentReleaseError("general_saved_version_proof_not_checked", category="remediation_required",
                                  detail=f"试跑有 {count} 项未检查，请重跑并完成检查后重新验证。")


def _verify_general_run(conn: Any, item: Mapping, refs: Mapping, run_id: str | None) -> dict:
    if not run_id:
        raise ContentReleaseError("general_saved_version_proof_required")
    run = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id=%s", (run_id,))
    if not run or not all((run.get("status") == "success", run.get("run_purpose") == "studio_eval",
            run.get("skill_id") == refs.get("skill_id"), run.get("skill_version_id") == refs.get("skill_version_id"),
            run.get("user_id") == refs.get("owner_user_id"), bool(run.get("ended_at")), not run.get("cancel_requested_at"))):
        raise ContentReleaseError("general_saved_version_proof_mismatch")
    inputs = loads_json(run.get("inputs_json"), {}) or {}
    snapshot = loads_json(run.get("skill_version_snapshot_json"), {}) or {}
    stamp = snapshot.get("content_release_proof") if isinstance(snapshot, dict) else None
    if not isinstance(stamp, dict) or not isinstance(inputs, dict):
        raise ContentReleaseError("general_saved_version_proof_content_mismatch")
    if (stamp.get("schema_version") != "content_release_target_run/v1"
            or stamp.get("deployment_id") != refs["release_metadata"]["deployment_id"]
            or stamp.get("content_hash") != item["content_hash"]):
        raise ContentReleaseError("general_saved_version_proof_content_mismatch")
    if not inputs or stamp.get("material_hash") != _general_material_fingerprint(conn, inputs):
        raise ContentReleaseError("general_saved_version_proof_material_mismatch")
    from app.services.skill_reference_scope_service import candidate, trial_doc_ids
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
    basis = candidate(version or {})
    if basis is not None:
        if snapshot.get('reference_basis_hash') != basis['hash']:
            raise ContentReleaseError('general_saved_version_reference_proof_mismatch')
        try:
            docs = trial_doc_ids(conn, run_id=run_id, user_id=run['user_id'], skill_id=refs['skill_id'], version_id=refs['skill_version_id'])
        except ValueError as exc:
            raise ContentReleaseError('general_saved_version_reference_proof_mismatch', detail=str(exc)) from exc
        if docs != [m['doc_id'] for m in basis['members'] if m['enabled']]:
            raise ContentReleaseError('general_saved_version_reference_proof_mismatch')
    from app.services.common_result_exit_service import verify_submission
    result = dict(output=run.get("output"), output_object=loads_json(run.get("output_object_json"), None),
                  trace=loads_json(run.get("agent_trace_json"), {}) or {})
    if not isinstance(result["trace"], dict) or not verify_submission(result, run_id=run_id, version_id=refs["skill_version_id"]):
        raise ContentReleaseError("general_saved_version_submission_invalid")
    _require_checked_run_proof(result)
    if item["family"] == "general_workflow_v2":
        children = fetch_all(conn, "SELECT * FROM general_runs WHERE parent_run_id=%s", (run_id,))
        if not children:
            raise ContentReleaseError("general_batch_child_proof_missing")
        for child in children:
            if (child.get("skill_id") != refs["judge_refs"]["skill_id"]
                    or child.get("skill_version_id") != refs["judge_refs"]["skill_version_id"]
                    or child.get("user_id") != refs["owner_user_id"] or child.get("status") != "success"):
                raise ContentReleaseError("general_batch_child_proof_mismatch")
            child_result = dict(output=child.get("output"), output_object=loads_json(child.get("output_object_json"), None),
                trace=loads_json(child.get("agent_trace_json"), {}) or {})
            if not verify_submission(child_result, run_id=child["run_id"], version_id=refs["judge_refs"]["skill_version_id"]):
                raise ContentReleaseError("general_batch_child_submission_invalid")
            _require_checked_run_proof(child_result)
    return dict(kind="general_saved_version", run_id=run_id, skill_version_id=refs["skill_version_id"],
                content_hash=item["content_hash"], material_hash=stamp["material_hash"],
                submission_hash=sha256_uri(canonical_json_bytes(result)), validated_at=utc_now_iso())


def _general_saved_run_proof(conn: Any, item: Mapping, refs: Mapping, run_id: str | None) -> dict:
    _check_general_target(conn, item, refs)
    knowledge = {i["asset_key"]: i for i in _items(conn, refs["release_metadata"]["deployment_id"]) if i["asset_type"] == "knowledge"}
    for key, doc in (refs.get("document_map") or {}).items():
        dependency = knowledge.get(key) or {}
        doc_refs = loads_json(dependency.get("target_refs_json"), {}) or {}
        if dependency.get("status") not in {"validated", "activated"} or doc_refs.get("kb_doc_id") != doc:
            raise ContentReleaseError("general_proof_knowledge_not_ready")
        _check_general_knowledge_refs(conn, doc_refs)
        row = fetch_one(conn, "SELECT index_status,is_searchable,availability_state FROM kb_documents WHERE doc_id=%s", (doc,))
        if not row or row["index_status"] != "success" or not row["is_searchable"] or row["availability_state"] not in {"ready", "ready_with_warnings"}:
            raise ContentReleaseError("general_proof_knowledge_not_ready")
    proof = _verify_general_run(conn, item, refs, run_id)
    if item.get('status') in ('validated', 'activated'):
        from app.services.skill_reference_scope_service import candidate
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
        basis = candidate(version or {})
        review = loads_json(item.get('proof_refs_json'), {}) or {}
        if basis is not None and (review.get('result_correct') is not True or review.get('run_id') != run_id
                or review.get('reference_basis_hash') != basis['hash']
                or not _general_reviewer(conn, review.get('reviewer_user_id'))):
            raise ContentReleaseError('general_saved_version_result_confirmation_required')
    return proof


def _general_reviewer(conn: Any, user_id: str | None) -> bool:
    row = fetch_one(conn, 'SELECT role,is_active FROM users WHERE user_id=%s', (user_id,)) if user_id else None
    return bool(row and row.get('role') == 'admin' and row.get('is_active'))


def _published_versions(conn: Any, skill_id: str) -> list[dict]:
    return fetch_all(conn, "SELECT skill_version_id,version_label FROM skill_versions WHERE skill_id=%s AND is_published=1", (skill_id,))


def _owns_general_publication(row: Mapping, refs: Mapping) -> bool:
    publication = refs.get("publication") or {}
    return bool(not refs.get("unchanged")
        and publication.get("deployment_id") == row["import_id"]
        and publication.get("generation") == row["job_generation"]
        and publication.get("after") == refs.get("skill_version_id"))


def _assert_general_inactive(conn: Any, items: list[dict]) -> None:
    for item in items:
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        if refs.get("skill_id") and fetch_one(conn, "SELECT 1 FROM general_runs WHERE skill_id=%s AND status IN ('queued','running','pending') LIMIT 1", (refs["skill_id"],)):
            raise ContentReleaseError("general_skill_active_run")


def _assert_general_maintenance(conn: Any, row: Mapping) -> None:
    fence = get_content_write_fence(conn)
    if not fence["active"] or fence["deployment_id"] != row["import_id"]:
        raise ContentReleaseError("general_release_maintenance_required")


def _check_general_batch_target(conn: Any, item: Mapping, refs: Mapping, *, published: bool = False, check_dependencies: bool = True) -> None:
    from copy import deepcopy
    from app.services.content_release_service import _general_configuration
    from app.services.general_skill_release_codec import project_general_batch_content
    from app.services.general_workflow_v2_service import compile_workflow_v2_for_version, workflow_v2_hashes
    payload = deepcopy(refs["source_payload"])
    row = fetch_one(conn, """SELECT row_to_json(s) AS skill,row_to_json(v) AS version FROM skills s
        JOIN skill_versions v ON v.skill_id=s.skill_id WHERE s.skill_id=%s AND v.skill_version_id=%s""",
        (refs["skill_id"], refs["skill_version_id"]))
    if not row:
        raise ContentReleaseError("general_batch_target_missing")
    payload["skill"], payload["version"] = _general_configuration(row["skill"], {**row["version"], "compiled_dsl_json": None})
    if payload["version"]["authoring_meta"].get("content_release") != refs["release_metadata"]:
        raise ContentReleaseError("general_batch_target_provenance_drift")
    definition = loads_json(row["version"]["compiled_dsl_json"], {}) or {}
    frozen = definition.get("frozen_dependencies") or {}
    judge = (frozen.get("skills") or {}).get("judge") or {}
    if any(judge.get(k) != refs["judge_refs"][k] for k in ("skill_id", "skill_version_id")):
        raise ContentReleaseError("general_batch_frozen_judge_mismatch")
    payload["editable_definition"] = deepcopy(definition)
    payload["editable_definition"].pop("frozen_dependencies", None)
    # Compiler adds host-normalized declarations; compare its editable output
    # saved at preparation, then compare the transported business projection.
    if payload["editable_definition"] != refs["editable_target"]:
        raise ContentReleaseError("general_batch_target_definition_drift")
    payload["editable_definition"] = deepcopy(refs["mapped_source_definition"])
    if sha256_uri(canonical_json_bytes(project_general_batch_content(payload))) != item["content_hash"]:
        raise ContentReleaseError("general_batch_target_content_drift")
    if not check_dependencies:
        if published and not row["version"]["is_published"]:
            raise ContentReleaseError("general_batch_not_published")
        return
    validation, issues, fresh = compile_workflow_v2_for_version(conn, parent_skill=row["skill"],
        workflow_definition=definition, user_id=refs["owner_user_id"], is_admin=True, freeze_dependencies=True)
    if validation == "error" or issues or workflow_v2_hashes(fresh) != workflow_v2_hashes(definition):
        raise ContentReleaseError("general_batch_dependency_drift")
    if published and not row["version"]["is_published"]:
        raise ContentReleaseError("general_batch_not_published")


def prepare_general_batch(conn: Any, deployment_id: str, *, actor_user_id: str | None = None) -> dict[str, Any]:
    """Explicit step-four action. Durable pending journal precedes any publication."""
    row = _load_deployment(conn, deployment_id, lock=True)
    if row["status"] not in _VALIDATION_STATES:
        raise ContentReleaseError("general_batch_prepare_state_invalid", current_state=row["status"])
    _assert_general_maintenance(conn, row)
    items = _items(conn, deployment_id)
    _assert_general_inactive(conn, items)
    batches = [i for i in items if i["family"] == "general_workflow_v2"]
    singles = {i["asset_key"]: i for i in items if i["family"] == "general_skill"}
    if not batches or not singles:
        raise ContentReleaseError("general_batch_dependency_required")
    manifest = (loads_json(row["result_json"], {}) or {})["manifest"]
    assets = {a["asset_key"]: a for a in manifest["assets"]}
    batches = [b for b in batches if any(key in singles for key in assets[b["asset_key"]]["dependencies"])]
    if not batches:
        raise ContentReleaseError("general_batch_dependency_required")
    generation = int(row["job_generation"])
    actor = actor_user_id or row["created_by"]
    for batch in batches:
        asset = assets[batch["asset_key"]]
        judges = [singles[key] for key in asset["dependencies"] if key in singles]
        if len(judges) != 1:
            raise ContentReleaseError("general_batch_judge_mismatch")
        single = judges[0]
        refs = loads_json(single["target_refs_json"], {}) or {}
        batch_refs = loads_json(batch["target_refs_json"], {}) or {}
        if single["status"] != "validated":
            raise ContentReleaseError("general_batch_single_validated_proof_required")
        _general_saved_run_proof(conn, single, refs, (loads_json(single["proof_refs_json"], {}) or {}).get("run_id"))
        publication = refs.get("publication") or {}
        if refs.get("unchanged"):
            # Also sanitize deployments installed before this ownership guard.
            refs.pop("publication", None)
            publication = {}
            _check_general_target(conn, single, refs, published=True)
            _save_general_refs(conn, deployment_id, single, refs, generation)
        if publication and not _owns_general_publication(row, refs):
            raise ContentReleaseError("general_publication_owner_mismatch", category="remediation_required")
        if batch_refs.get("skill_version_id"):
            _check_general_target(conn, single, refs, published=True)
            _check_general_batch_target(conn, batch, batch_refs)
            continue
        if publication.get("stage") == "publish_pending":
            # A lost response is safe to reconcile only with a durable exact
            # publication snapshot. Never retry an uncertain write blindly.
            live = fetch_one(conn, "SELECT is_published,snapshot_digest FROM skill_versions WHERE skill_version_id=%s", (refs["skill_version_id"],))
            if not live or not live["is_published"] or not live["snapshot_digest"]:
                raise ContentReleaseError("general_publish_pending_reconciliation_required", category="remediation_required")
            _check_general_target(conn, single, refs, published=True)
            publication["stage"] = "published"
        if not refs.get("unchanged") and publication.get("stage") != "published":
            publication = dict(stage="publish_pending", before=_published_versions(conn, refs["skill_id"]),
                after=refs["skill_version_id"], actor=actor, deployment_id=deployment_id,
                generation=generation, started_at=utc_now_iso())
            from app.services.skill_reference_scope_service import baseline, candidate
            observed = baseline(conn, refs['skill_id'])
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
            publication.update(before_reference_hash=observed['hash'], after_reference_hash=(candidate(version) or {}).get('hash', observed['hash']))
            refs["publication"] = publication
            _save_general_refs(conn, deployment_id, single, refs, generation)
            conn.commit()
            row = _load_deployment(conn, deployment_id, lock=True)
            if int(row["job_generation"]) != generation:
                raise ContentReleaseError("content_install_owner_lost")
            _assert_general_maintenance(conn, row)
            _assert_general_inactive(conn, _items(conn, deployment_id))
            try:
                from app.services.skill_service import publish_version
                publish_version(conn, refs["skill_id"], refs["skill_version_id"], f"content release {row['release_id']} prepare batch",
                    user_id=actor, is_admin=True, caller="content_release_prepare_batch")
                _check_general_target(conn, single, refs, published=True)
                publication.update(stage="published", published_at=utc_now_iso())
                refs["publication"] = publication
                _save_general_refs(conn, deployment_id, single, refs, generation)
                result = loads_json(row["result_json"], {}) or {}
                result.setdefault("general_publications", []).append(dict(asset_key=single["asset_key"], **publication))
                conn.execute("UPDATE skill_asset_imports SET result_json=%s WHERE import_id=%s", (dumps_json(result), deployment_id))
                conn.commit()
            except Exception as exc:
                conn.rollback()
                live = fetch_one(conn, "SELECT is_published,snapshot_digest FROM skill_versions WHERE skill_version_id=%s", (refs["skill_version_id"],))
                stage = "batch_prepare_failed" if live and live["is_published"] and live["snapshot_digest"] else "publish_failed"
                return _general_stage_failed(conn, deployment_id, single, refs, generation, stage, exc)
        elif _owns_general_publication(row, refs):
            refs["publication"] = publication
            _save_general_refs(conn, deployment_id, single, refs, generation)
            result = loads_json(row["result_json"], {}) or {}
            if not any(p.get("after") == refs["skill_version_id"] for p in result.get("general_publications") or []):
                result.setdefault("general_publications", []).append(dict(asset_key=single["asset_key"], **publication))
                conn.execute("UPDATE skill_asset_imports SET result_json=%s WHERE import_id=%s", (dumps_json(result), deployment_id))
            conn.commit()
        row = _load_deployment(conn, deployment_id, lock=True)
        if int(row["job_generation"]) != generation:
            raise ContentReleaseError("content_install_owner_lost")
        _assert_general_maintenance(conn, row)
        _assert_general_inactive(conn, _items(conn, deployment_id))
        try:
            from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
            materialize_table_batch_after_publish(conn, skill_id=refs["skill_id"], version_id=refs["skill_version_id"],
                content_release=dict(deployment=row, single=single, single_refs=refs, batch=batch, asset=asset))
            conn.execute("UPDATE skill_asset_imports SET status='validation_required',error_code=NULL,error_detail=NULL,row_version=row_version+1 WHERE import_id=%s", (deployment_id,))
            conn.commit()
        except Exception as exc:
            conn.rollback()
            return _general_stage_failed(conn, deployment_id, single, refs, generation, "batch_prepare_failed", exc)
    return get_content_deployment(conn, deployment_id)


def _save_general_refs(conn: Any, deployment_id: str, item: Mapping, refs: Mapping, generation: int) -> None:
    updated = conn.execute("""UPDATE content_deployment_items SET target_refs_json=%s,row_version=row_version+1,updated_at=%s
        WHERE import_id=%s AND asset_key=%s AND job_generation=%s""",
        (dumps_json(refs), utc_now_iso(), deployment_id, item["asset_key"], generation))
    if updated.rowcount != 1:
        raise ContentReleaseError("content_install_owner_lost")


def _general_stage_failed(conn: Any, deployment_id: str, item: Mapping, refs: dict, generation: int, stage: str, exc: Exception) -> dict:
    row = _load_deployment(conn, deployment_id, lock=True)
    if int(row["job_generation"]) != generation:
        raise ContentReleaseError("content_install_owner_lost")
    if _owns_general_publication(row, refs):
        refs["publication"]["stage"] = "failed" if stage == "publish_failed" else "published"
        refs["publication"].update(error_stage=stage, error=str(exc), failed_at=utc_now_iso())
    _save_general_refs(conn, deployment_id, item, refs, generation)
    conn.execute("""UPDATE skill_asset_imports SET status='validation_failed',error_code=%s,error_detail=%s,
        row_version=row_version+1,updated_at=%s WHERE import_id=%s""", (stage, str(exc), utc_now_iso(), deployment_id))
    conn.commit()
    return get_content_deployment(conn, deployment_id)


def _rollback_general_publications(conn: Any, row: Mapping) -> None:
    """Existing exact label gate, child first. No SQL publication repair."""
    from app.services.skill_service import rollback_skill
    _restore_replacements(conn, (loads_json(row.get("activation_snapshot_json"), {}) or {}).get("replacements", []))
    journal = []
    for item in sorted(_items(conn, row["import_id"]), key=lambda i: i["family"] == "general_workflow_v2"):
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        publication = refs.get("publication") or {}
        if publication.get("stage") != "published" or not _owns_general_publication(row, refs):
            continue
        before = publication.get("before") or []
        entry = dict(asset_key=item["asset_key"], before=before, after=refs.get("skill_version_id"))
        try:
            if len(before) != 1:
                raise ValueError("general_rollback_baseline_missing_or_ambiguous")
            with conn.transaction():
                rollback_skill(conn, refs["skill_id"], before[0]["skill_version_id"], user_id=row.get('created_by') or 'system',
                    is_admin=True, _content_restore_deployment_id=row['import_id'])
                if [v["skill_version_id"] for v in _published_versions(conn, refs["skill_id"])] != [before[0]["skill_version_id"]]:
                    raise ValueError("general_rollback_exact_version_mismatch")
            entry["status"] = "rolled_back"
        except Exception as exc:
            entry.update(status="restore_required", error=str(exc))
            journal.append(entry)
            break
        journal.append(entry)
    result = loads_json(row["result_json"], {}) or {}
    result["general_rollback"] = journal
    conn.execute("UPDATE skill_asset_imports SET status='restore_required',result_json=%s,error_code='restore_required',row_version=row_version+1 WHERE import_id=%s",
                 (dumps_json(result), row["import_id"]))


def activate_content_deployment(conn: Any, deployment_id: str, *,
        confirmed_removals: list[str] | None = None,
        retained_removals: list[str] | None = None,
        replacements: Mapping[str, str] | None = None,
        activated_by: str | None = None) -> dict[str, Any]:
    decision_row = _load_deployment(conn, deployment_id, lock=True)
    if decision_row["status"] == "ready_to_activate":
        _check_target_decisions(conn, decision_row, confirmed_removals=confirmed_removals,
                                retained_removals=retained_removals, replacements=replacements)
    general = any(i["family"] == "general_skill" for i in _items(conn, deployment_id))
    row = decision_row
    if general and row["status"] == "ready_to_activate":
        _assert_general_maintenance(conn, row)
        _assert_general_inactive(conn, _items(conn, deployment_id))
    try:
        return _activate_content_deployment(conn, deployment_id, confirmed_removals=confirmed_removals,
                                            retained_removals=retained_removals,
                                            replacements=replacements, activated_by=activated_by)
    except Exception as exc:
        conn.rollback()
        if isinstance(exc, ContentReleaseError) and exc.code in {
            "managed_asset_removal_confirmation_required", "managed_asset_removal_confirmation_mismatch",
            "managed_asset_removal_blocked", "content_replacement_blocked",
            "managed_asset_retention_invalid",
        }:
            raise  # A decision recheck before activation writes needs confirmation, not publication recovery.
        if not general:
            raise
        row = _load_deployment(conn, deployment_id, lock=True)
        # If final commit succeeded, retry smoke; never roll back a lost response.
        if row["status"] in {"activated", "activated_pending_smoke", "activated_degraded"}:
            return retry_content_deployment_smoke(conn, deployment_id)
        if row["status"] != "ready_to_activate":
            raise
        _rollback_general_publications(conn, row)
        detail = exc.detail if isinstance(exc, ContentReleaseError) else str(exc)
        conn.execute("UPDATE skill_asset_imports SET error_detail=%s WHERE import_id=%s", (detail, deployment_id))
        conn.commit()
        return get_content_deployment(conn, deployment_id)


def validate_content_deployment_asset(
    conn: Any,
    deployment_id: str,
    *,
    asset_key: str,
    proof_run_id: str | None,
    actor_user_id: str | None = None,
    result_correct: bool = False,
    reviewed_version_id: str | None = None,
    reviewed_basis_hash: str | None = None,
) -> dict[str, Any]:
    row = _load_deployment(conn, deployment_id, lock=True)
    status = str(row.get("status") or "")
    if status not in _VALIDATION_STATES:
        raise ContentReleaseError(
            "content_validation_state_invalid",
            current_state=status,
            target_step=_ui_step(status),
        )
    item = fetch_one(
        conn,
        "SELECT * FROM content_deployment_items WHERE import_id=%s AND asset_key=%s",
        (deployment_id, asset_key),
    )
    if not item:
        raise ContentReleaseError("content_deployment_asset_not_found")
    if str(item.get("status") or "") == "validated":
        return get_content_deployment(conn, deployment_id)
    refs = loads_json(item.get("target_refs_json"), {}) or {}
    family = str(item.get("family") or "")
    proof_run_id = str(proof_run_id or "").strip() or None
    proof: dict[str, Any]
    try:
        if family == "general_skill":
            proof = _general_saved_run_proof(conn, item, refs, proof_run_id)
            from app.services.skill_reference_scope_service import candidate, trial_doc_ids
            candidate_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
            basis = candidate(candidate_version or {})
            if basis is not None:
                if not result_correct or reviewed_version_id != refs['skill_version_id'] or reviewed_basis_hash != basis['hash']:
                    raise ContentReleaseError('general_saved_version_result_confirmation_required')
                docs = trial_doc_ids(conn, run_id=proof_run_id, user_id=refs['owner_user_id'], skill_id=refs['skill_id'], version_id=reviewed_version_id)
                if docs != [m['doc_id'] for m in basis['members'] if m['enabled']]:
                    raise ContentReleaseError('general_saved_version_reference_proof_mismatch')
            from app.services.patient_record_publish_service import has_encounter_input, approve_encounter_trial
            version = fetch_one(conn, "SELECT input_schema_json FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s",
                                (refs["skill_id"], refs["skill_version_id"]))
            with conn.transaction():
                if version and has_encounter_input(version):
                    try:
                        approve_encounter_trial(conn, skill_id=refs["skill_id"], version_id=refs["skill_version_id"],
                            run_id=proof_run_id, user_id=actor_user_id or row["created_by"])
                    except (ValueError, PermissionError) as exc:
                        raise ContentReleaseError("content_encounter_trial_approval_failed", detail=str(exc)) from exc
                if basis is not None:
                    if not _general_reviewer(conn, actor_user_id):
                        raise ContentReleaseError('general_saved_version_result_reviewer_forbidden')
                    proof.update(result_correct=True, reviewer_user_id=actor_user_id, run_user_id=refs['owner_user_id'], reference_basis_hash=basis['hash'])
        elif family == "general_workflow_v2":
            if refs.get("install_stage") == "awaiting_single_publish":
                raise ContentReleaseError("general_batch_prepare_required")
            if refs.get("source_payload"):
                _check_general_batch_target(conn, item, refs)
                _verify_general_run(conn, item, refs, proof_run_id)
            if not proof_run_id:
                raise ContentReleaseError("workflow_v2_studio_eval_proof_required", category="remediation_required")
            skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id=%s", (refs.get("skill_id"),))
            version = fetch_one(
                conn,
                "SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s",
                (refs.get("skill_id"), refs.get("skill_version_id")),
            )
            run = fetch_one(
                conn,
                """SELECT run_id,user_id,status,run_purpose,skill_id,skill_version_id,ended_at,output_object_json
                   FROM general_runs WHERE run_id=%s""",
                (proof_run_id,),
            )
            if not skill or not version or not run:
                raise ContentReleaseError("workflow_v2_studio_eval_proof_not_found")
            if not all(
                (
                    str(run.get("status") or "") == "success",
                    str(run.get("run_purpose") or "") == "studio_eval",
                    str(run.get("skill_id") or "") == str(refs.get("skill_id") or ""),
                    str(run.get("skill_version_id") or "") == str(refs.get("skill_version_id") or ""),
                    str(run.get("user_id") or "") == str(refs.get("owner_user_id") or ""),
                )
            ):
                raise ContentReleaseError("workflow_v2_studio_eval_proof_mismatch")
            _require_checked_run_proof(dict(output_object=loads_json(run.get("output_object_json"), None)))
            from app.services.general_workflow_v2_service import (
                compile_workflow_v2_for_version,
                match_workflow_v2_proof_runs,
                workflow_v2_hashes,
            )

            definition = loads_json(version.get("compiled_dsl_json"), {}) or {}
            validation, issues, frozen = compile_workflow_v2_for_version(
                conn,
                parent_skill=dict(skill),
                workflow_definition=definition,
                user_id=str(refs.get("owner_user_id") or ""),
                is_admin=True,
                freeze_dependencies=True,
            )
            if validation == "error" or issues:
                raise ContentReleaseError("workflow_v2_target_freeze_failed")
            matched = match_workflow_v2_proof_runs(
                conn,
                skill_id=str(refs["skill_id"]),
                version_id=str(refs["skill_version_id"]),
                workflow_definition=frozen,
                owner_user_id=str(refs["owner_user_id"]),
            )
            if proof_run_id not in matched["matched_runs"]:
                raise ContentReleaseError("workflow_v2_studio_eval_proof_hash_mismatch")
            proof = {
                "kind": "workflow_v2_full_studio_eval",
                "run_id": proof_run_id,
                "skill_version_id": refs.get("skill_version_id"),
                "hashes": workflow_v2_hashes(frozen),
                "validated_at": utc_now_iso(),
            }
        elif family in {"uploaded_knowledge", "distilled_knowledge"}:
            existing = loads_json(item.get("proof_refs_json"), {}) or {}
            if existing.get("kind") != "deterministic_retrieval_probe":
                raise ContentReleaseError("knowledge_retrieval_probe_required")
            proof = existing
        else:
            raise ContentReleaseError("unsupported_asset_family")
    except ContentReleaseError as exc:
        conn.execute(
            """UPDATE content_deployment_items
               SET status='validation_failed',error_code=%s,error_detail=%s,
                   row_version=row_version+1,updated_at=%s
               WHERE import_id=%s AND asset_key=%s""",
            (exc.code, exc.detail, utc_now_iso(), deployment_id, asset_key),
        )
        conn.execute(
            """UPDATE skill_asset_imports
               SET status='validation_failed',error_code=%s,error_detail=%s,
                   row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
            (exc.code, exc.detail, utc_now_iso(), deployment_id),
        )
        return get_content_deployment(conn, deployment_id)
    conn.execute(
        """UPDATE content_deployment_items
           SET status='validated',proof_refs_json=%s,error_code=NULL,error_detail=NULL,
               row_version=row_version+1,updated_at=%s
           WHERE import_id=%s AND asset_key=%s""",
        (dumps_json(proof), utc_now_iso(), deployment_id, asset_key),
    )
    remaining = fetch_one(
        conn,
        """SELECT COUNT(*) AS n FROM content_deployment_items
           WHERE import_id=%s AND required IS TRUE AND asset_key<>%s AND status<>'validated'""",
        (deployment_id, asset_key),
    )
    next_status = "ready_to_activate" if int((remaining or {}).get("n") or 0) == 0 else "validation_required"
    conn.execute(
        """UPDATE skill_asset_imports
           SET status=%s,error_code=NULL,error_detail=NULL,row_version=row_version+1,updated_at=%s
           WHERE import_id=%s""",
        (next_status, utc_now_iso(), deployment_id),
    )
    return get_content_deployment(conn, deployment_id)


def _plan_items(conn: Any, deployment_id: str) -> list[dict[str, Any]]:
    """Preflight has no staged IDs yet: include existing IDs for retained assets."""
    items = [dict(item) for item in _items(conn, deployment_id)]
    row = _load_deployment(conn, deployment_id)
    managed = fetch_all(conn, "SELECT * FROM content_managed_assets WHERE target_environment_key=%s",
                        (row["target_environment_key"],))
    by_key = {(m["asset_type"], m["asset_key"]): m for m in managed}
    for item in items:
        if not (loads_json(item.get("target_refs_json"), {}) or {}).get("skill_id"):
            previous = by_key.get((item["asset_type"], item["asset_key"]))
            if previous:
                item["target_refs_json"] = previous["target_refs_json"]
    return items


def _removal_reason(problem: Mapping[str, Any]) -> str:
    if problem["code"] == "reused_asset_removal_blocked":
        return f"{problem['asset_key']} 是复用的本机资产，不能随发布下线"
    if problem["code"] == "required_skill_removal_blocked":
        return f"{problem['asset_key']} 是平台运行必需的能力，不能下线"
    consumers = "、".join(f"『{key}』" for key in problem.get("consumer_keys") or [])
    return f"『{problem.get('label') or problem['asset_key']}』还在被{consumers}使用，请把使用它的能力也一起取代或下线"


def _project_removals(conn: Any, removals: list[dict], blockers: list[dict]) -> list[dict]:
    projected = []
    for managed in removals:
        refs = loads_json(managed.get("target_refs_json"), {}) or {}
        if managed["asset_type"] in {"skill", "workflow"}:
            target = fetch_one(conn, "SELECT skill_name AS label FROM skills WHERE skill_id=%s", (refs.get("skill_id"),))
        else:
            target = fetch_one(conn, "SELECT doc_title AS label FROM kb_documents WHERE doc_id=%s", (refs.get("kb_doc_id"),))
        label = (target or {}).get("label") or managed["asset_key"]
        projected.append(dict(asset_key=managed["asset_key"], asset_type=managed["asset_type"], label=label,
            retain_by_default=_retain_removal_by_default(managed),
            blockers=[{**b, "detail": _removal_reason({**b, "label": label})}
                      for b in blockers if b["asset_key"] == managed["asset_key"]]))
    return projected


def _replacement_candidates(conn: Any, items: list[dict]) -> list[dict]:
    from app.services.seed_skill_policy import seed_policy
    package_ids = {(loads_json(i.get("target_refs_json"), {}) or {}).get("skill_id") for i in items}
    package_codes = {i["asset_key"].removeprefix("skill:") for i in items if i["asset_type"] in {"skill", "workflow"}}
    rows = fetch_all(conn, """SELECT s.skill_id,s.skill_code,s.skill_name,s.status,v.runtime_mode
        FROM skills s JOIN LATERAL (
            SELECT runtime_mode FROM skill_versions WHERE skill_id=s.skill_id
            ORDER BY is_published DESC,created_at DESC,skill_version_id DESC LIMIT 1
        ) v ON TRUE WHERE s.status IN ('published','draft') ORDER BY s.skill_name,s.skill_id""")
    return [dict(skill_id=r["skill_id"], label=r["skill_name"], status=r["status"],
                 asset_type="workflow" if r["runtime_mode"] == "workflow" else "skill")
            for r in rows if r["skill_id"] not in package_ids and r["skill_code"] not in package_codes
            and not ((policy := seed_policy(r["skill_code"])) and policy.required)]


def _retain_removal_by_default(managed: Mapping) -> bool:
    refs = loads_json(managed.get("target_refs_json"), {}) or {}
    return managed["asset_type"] == "knowledge" and bool(
        refs.get("reused") or refs.get("owned_by_deployment") is False)


def _check_target_decisions(conn: Any, row: Mapping, *, confirmed_removals: list[str] | None,
                            retained_removals: list[str] | None = None,
                            replacements: Mapping[str, str] | None) -> tuple[dict, list[dict], list[dict]]:
    saved = (loads_json(row.get("result_json"), {}) or {}).get("target_decisions") or {}
    confirmed = confirmed_removals if confirmed_removals is not None else saved.get("confirmed_removals", [])
    retained = retained_removals if retained_removals is not None else saved.get("retained_removals", [])
    chosen = dict(replacements if replacements is not None else saved.get("replacements", {}))
    items = _plan_items(conn, row["import_id"])
    removals, blockers = _removal_blockers(conn, target_environment_key=row["target_environment_key"],
                                         desired_items=items, replacement_skill_ids=set(chosen.values()))
    expected = {m["asset_key"] for m in removals}
    knowledge = {m["asset_key"] for m in removals if m["asset_type"] == "knowledge"}
    automatic = {m["asset_key"] for m in removals if _retain_removal_by_default(m)}
    if len(retained) != len(set(retained)) or not set(retained) <= knowledge or set(retained) & set(confirmed):
        raise ContentReleaseError("managed_asset_retention_invalid", category="remediation_required",
                                  detail="仅待移除的资料可以保留，且不能重复选择或同时确认下线",
                                  removals=_project_removals(conn, removals, blockers))
    retained_keys = set(retained) | automatic
    # Old clients may still confirm reused documents. They are always detached,
    # never archived, and the effective decision is recorded as retention.
    if len(confirmed) != len(set(confirmed)) or (set(confirmed) | retained_keys) != expected:
        raise ContentReleaseError("managed_asset_removal_confirmation_required" if expected - retained_keys and not confirmed
                                  else "managed_asset_removal_confirmation_mismatch", category="remediation_required",
                                  detail="待下线清单已重新检查，请逐项重新确认", blockers=blockers,
                                  removals=_project_removals(conn, removals, blockers))
    # A retained document stays searchable, so its other consumers are unaffected.
    blockers = [b for b in blockers if not (b["code"] == "managed_asset_in_use_by_unmanaged_consumer"
                                            and b["asset_key"] in retained_keys)]
    if blockers:
        raise ContentReleaseError("managed_asset_removal_blocked", category="remediation_required", blockers=blockers,
                                  detail="；".join(_removal_reason(b) for b in blockers))
    plan = []
    if chosen:
        by_key = {i["asset_key"]: i for i in items if i["asset_type"] in {"skill", "workflow"}}
        # Lock every selected target, then re-read its current status and version type.
        for old_id in sorted(set(chosen.values())):
            fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE", (old_id,))
        candidates = {c["skill_id"]: c for c in _replacement_candidates(conn, items)}
        managed = fetch_all(conn, "SELECT * FROM content_managed_assets WHERE lifecycle_state='active'")
        for key, old_id in chosen.items():
            item, target = by_key.get(key), candidates.get(old_id)
            if not item or not target or target["asset_type"] != item["asset_type"]:
                raise ContentReleaseError("content_replacement_target_invalid", detail="取代对象不存在、已归档、属于本包或类型不一致")
            if list(chosen.values()).count(old_id) != 1:
                raise ContentReleaseError("content_replacement_target_duplicate")
            for m in managed:
                if (loads_json(m.get("target_refs_json"), {}) or {}).get("skill_id") == old_id:
                    if m["target_environment_key"] != row["target_environment_key"] or m["asset_key"] not in expected:
                        raise ContentReleaseError("content_replacement_managed_removal_required")
            refs = loads_json(item.get("target_refs_json"), {}) or {}
            plan.append(dict(asset_key=key, old_skill_id=old_id, new_skill_id=refs.get("skill_id")))
        allowed = _asset_skill_ids(items + removals) | set(chosen.values())
        retiring = _asset_skill_ids(removals)
        replacement_blockers = []
        for change in plan:
            if change["old_skill_id"] in retiring:
                continue  # Already checked by the same query in _removal_blockers.
            target = candidates[change["old_skill_id"]]
            problem = _skill_reference_blocker(conn, skill_id=change["old_skill_id"],
                asset_key=change["asset_key"], allowed_consumer_ids=allowed, label=target.get("label"))
            if problem:
                replacement_blockers.append(problem)
        if replacement_blockers:
            raise ContentReleaseError("content_replacement_blocked", category="remediation_required",
                blockers=replacement_blockers, detail="；".join(_removal_reason(b) for b in replacement_blockers))
    return dict(confirmed_removals=sorted(set(confirmed) - automatic),
                retained_removals=sorted(retained_keys), replacements=chosen), removals, plan


def _restore_replacements(conn: Any, changes: list[dict]) -> None:
    from app.services.skill_lifecycle_service import restore_skill
    for change in reversed(changes):
        skill = fetch_one(conn, "SELECT status,replaced_by_skill_id FROM skills WHERE skill_id=%s FOR UPDATE",
                          (change["old_skill_id"],))
        before = change["before"]["skill"]
        if skill and skill.get("status") == before["status"] and skill.get("replaced_by_skill_id") == before.get("replaced_by_skill_id"):
            continue  # Whole-database restore already restored the lifecycle state.
        if not skill or skill.get("status") != "archived" or skill.get("replaced_by_skill_id") != change["new_skill_id"]:
            raise ContentReleaseError("content_replacement_restore_drift", category="restore_required")
        restore_skill(conn, change["old_skill_id"], commit=False, previous_state=change["before"])


def _asset_skill_ids(items: list[dict]) -> set[str]:
    return {str(refs["skill_id"]) for item in items
            if item.get("asset_type") in {"skill", "workflow"}
            if (refs := loads_json(item.get("target_refs_json"), {}) or {}).get("skill_id")}


def _skill_reference_blocker(conn: Any, *, skill_id: str, asset_key: str,
                             allowed_consumer_ids: set[str], label: str | None = None) -> dict | None:
    inbound = fetch_all(conn, """SELECT DISTINCT s.skill_id,s.skill_code,s.skill_name
        FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id
        WHERE v.is_published=1 AND s.status<>'archived'
          AND v.compiled_dsl_json LIKE %s AND s.skill_id<>%s
        ORDER BY s.skill_code,s.skill_id""", (f"%{skill_id}%", skill_id))
    consumers = [row for row in inbound if str(row.get("skill_id") or "") not in allowed_consumer_ids]
    if not consumers:
        return None
    return dict(code="managed_asset_in_use_by_unmanaged_consumer", asset_key=asset_key, label=label,
                consumer_skill_ids=[str(row["skill_id"]) for row in consumers],
                consumer_keys=[f"{row.get('skill_name') or row.get('skill_code') or row['skill_id']}（{row.get('skill_code') or row['skill_id']}）"
                               for row in consumers])


def _removal_blockers(
    conn: Any,
    *,
    target_environment_key: str,
    desired_items: list[dict[str, Any]],
    replacement_skill_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    desired_identities = {(str(item["asset_type"]), str(item["asset_key"])) for item in desired_items}
    current = fetch_all(
        conn,
        """SELECT * FROM content_managed_assets
           WHERE target_environment_key=%s AND lifecycle_state='active'""",
        (target_environment_key,),
    )
    removals = [
        item
        for item in current
        if (str(item["asset_type"]), str(item["asset_key"])) not in desired_identities
    ]
    allowed_consumer_ids = _asset_skill_ids(desired_items + removals) | (replacement_skill_ids or set())
    blockers: list[dict[str, Any]] = []
    for managed in removals:
        refs = loads_json(managed.get("target_refs_json"), {}) or {}
        if managed["asset_type"] in {"skill", "workflow"}:
            from app.services.seed_skill_policy import seed_policy
            target = fetch_one(conn, "SELECT skill_code,skill_name FROM skills WHERE skill_id=%s", (refs.get("skill_id"),))
            policy = seed_policy((target or {}).get("skill_code"))
            if policy and policy.required:
                blockers.append({"code": "required_skill_removal_blocked", "asset_key": managed["asset_key"]})
                continue
        if not _retain_removal_by_default(managed) and (refs.get("reused") or refs.get("owned_by_deployment") is False):
            blockers.append({"code": "reused_asset_removal_blocked", "asset_key": managed["asset_key"]})
            continue
        if managed["asset_type"] == "knowledge" and _retain_removal_by_default(managed):
            continue  # Detached, never archived: its consumers keep working.
        if managed["asset_type"] == "knowledge":
            inbound = fetch_all(
                conn,
                """SELECT DISTINCT s.skill_id,s.skill_code,s.skill_name
                   FROM skill_kb_bindings b JOIN skills s ON s.skill_id=b.skill_id
                   WHERE b.doc_id=%s AND b.enabled IS TRUE""",
                (refs.get("kb_doc_id"),),
            )
            unmanaged = [row for row in inbound if str(row.get("skill_id") or "") not in allowed_consumer_ids]
            if unmanaged:
                blockers.append(
                    {
                        "code": "managed_asset_in_use_by_unmanaged_consumer",
                        "asset_key": managed["asset_key"],
                        "consumer_keys": [f"{row.get('skill_name') or row.get('skill_code') or row['skill_id']}（{row.get('skill_code') or row['skill_id']}）"
                                          for row in unmanaged],
                        "consumer_skill_ids": [str(row["skill_id"]) for row in unmanaged],
                    }
                )
        elif managed["asset_type"] in {"skill", "workflow"}:
            problem = _skill_reference_blocker(conn, skill_id=str(refs.get("skill_id") or ""),
                asset_key=managed["asset_key"], allowed_consumer_ids=allowed_consumer_ids,
                label=(target or {}).get("skill_name"))
            if problem:
                blockers.append(problem)
    return removals, blockers


def _receipt_hash(receipt: Mapping[str, Any]) -> str:
    value = dict(receipt)
    value.pop("receipt_hash", None)
    return sha256_uri(canonical_json_bytes(value))


def _write_receipt_file(row: Mapping[str, Any], receipt: Mapping[str, Any]) -> Path:
    root = Path(str(row["archive_path"])).resolve(strict=True).parent
    path = root / "target-state-receipt.json"
    temp = root / f".target-state-receipt.{uuid.uuid4().hex}.tmp"
    temp.write_bytes(canonical_json_bytes(receipt) + b"\n")
    os.chmod(temp, 0o600)
    os.replace(temp, path)
    return path


def _build_activated_receipt(
    conn: Any,
    row: Mapping[str, Any],
    *,
    smoke: Mapping[str, Any],
) -> dict[str, Any]:
    result = loads_json(row.get("result_json"), {}) or {}
    previous = fetch_one(
        conn,
        """SELECT result_json FROM skill_asset_imports
           WHERE target_environment_key=%s AND import_id<>%s
             AND status IN ('activated','restore_required','activated_degraded')
           ORDER BY updated_at DESC LIMIT 1""",
        (row["target_environment_key"], row["import_id"]),
    )
    previous_receipt = (loads_json((previous or {}).get("result_json"), {}) or {}).get("receipt") or {}
    receipt = {
        "schema_version": CONTENT_RECEIPT_SCHEMA_VERSION,
        "receipt_id": str(uuid.uuid4()),
        "receipt_kind": "activated",
        "target_environment_key": row["target_environment_key"],
        "release_id": row["release_id"],
        "deployment_id": row["import_id"],
        "desired_state_hash": row["desired_state_hash"],
        "manifest_hash": row["manifest_hash"],
        "package_hash": row["package_hash"],
        "previous_receipt_id": previous_receipt.get("receipt_id"),
        "activated_at": utc_now_iso(),
        "smoke": dict(smoke),
        "removals": (loads_json(row.get("activation_snapshot_json"), {}) or {}).get("removals", []),
        "retained_removals": (loads_json(row.get("activation_snapshot_json"), {}) or {}).get("retained_removals", []),
        "replacements": [
            {key: change[key] for key in ("asset_key", "old_skill_id", "new_skill_id")}
            for change in (loads_json(row.get("activation_snapshot_json"), {}) or {}).get("replacements", [])
        ],
        "record_batch_derivations": (loads_json(row.get("activation_snapshot_json"), {}) or {}).get("record_batch_derivations", []),
        "assets": [
            {
                "asset_type": item["asset_type"],
                "asset_key": item["asset_key"],
                "content_hash": item["content_hash"],
                "target_refs": loads_json(item.get("target_refs_json"), {}) or {},
                "proof_hash": sha256_uri(canonical_json_bytes(loads_json(item.get("proof_refs_json"), {}) or {})),
            }
            for item in _items(conn, str(row["import_id"]))
        ],
    }
    receipt["receipt_hash"] = _receipt_hash(receipt)
    return receipt


def _post_activation_smoke(conn: Any, row: Mapping[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    for item in _items(conn, str(row["import_id"])):
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        if item["asset_type"] in {"skill", "workflow"}:
            live = fetch_one(
                conn,
                """SELECT s.status,s.visibility_scope,v.is_published
                   FROM skills s JOIN skill_versions v ON v.skill_id=s.skill_id
                   WHERE s.skill_id=%s AND v.skill_version_id=%s""",
                (refs.get("skill_id"), refs.get("skill_version_id")),
            )
            passed = bool(
                live
                and live.get("status") == "published"
                and live.get("visibility_scope") == "system"
                and live.get("is_published")
            )
        else:
            live = fetch_one(
                conn,
                """SELECT index_status,is_searchable,availability_state
                   FROM kb_documents WHERE doc_id=%s""",
                (refs.get("kb_doc_id"),),
            )
            passed = bool(
                live
                and live.get("index_status") == "success"
                and live.get("is_searchable")
                and live.get("availability_state") in {"ready", "ready_with_warnings"}
            )
        if passed and (item["family"] == "general_skill" or refs.get("source_payload")):
            try:
                if item["family"] == "general_skill":
                    _check_general_target(conn, item, refs, published=True)
                else:
                    _check_general_batch_target(conn, item, refs, published=True)
            except (ContentReleaseError, ValueError, OSError, KeyError):
                passed = False
        checks.append({"asset_key": item["asset_key"], "passed": passed})
    return {
        "status": "pass" if all(item["passed"] for item in checks) else "failed",
        "checked_at": utc_now_iso(),
        "checks": checks,
    }


def _activate_content_deployment(conn: Any, deployment_id: str, *,
        confirmed_removals: list[str] | None = None,
        retained_removals: list[str] | None = None,
        replacements: Mapping[str, str] | None = None,
        activated_by: str | None = None) -> dict[str, Any]:
    row = _load_deployment(conn, deployment_id, lock=True)
    status = str(row.get("status") or "")
    if status == "activated":
        return get_content_deployment(conn, deployment_id)
    if status != "ready_to_activate":
        raise ContentReleaseError(
            "content_activation_state_invalid",
            current_state=status,
            target_step=_ui_step(status),
        )
    missing = fetch_one(
        conn,
        """SELECT COUNT(*) AS n FROM content_deployment_items
           WHERE import_id=%s AND required IS TRUE AND status<>'validated'""",
        (deployment_id,),
    )
    if int((missing or {}).get("n") or 0):
        raise ContentReleaseError("content_activation_validation_required")
    current = fetch_one(
        conn,
        """SELECT * FROM skill_asset_imports
           WHERE target_environment_key=%s AND is_current IS TRUE FOR UPDATE""",
        (row["target_environment_key"],),
    )
    if current:
        current_result = loads_json(current.get("result_json"), {}) or {}
        receipt = current_result.get("receipt") if isinstance(current_result.get("receipt"), dict) else {}
        manifest = (loads_json(row.get("result_json"), {}) or {}).get("manifest") or {}
        based_on = manifest.get("based_on") if isinstance(manifest.get("based_on"), dict) else {}
        if not (
            based_on.get("desired_state_hash") == current.get("desired_state_hash")
            and based_on.get("receipt_id") == receipt.get("receipt_id")
        ):
            raise ContentReleaseError("deployment_base_changed_before_activation")
    desired_items = _items(conn, deployment_id)
    if any(i["family"] == "general_skill" for i in desired_items):
        _assert_general_maintenance(conn, row)
        _assert_general_inactive(conn, desired_items)
        for item in desired_items:
            refs = loads_json(item.get("target_refs_json"), {}) or {}
            proof = loads_json(item.get("proof_refs_json"), {}) or {}
            if item["family"] == "general_skill":
                _general_saved_run_proof(conn, item, refs, proof.get("run_id"))
            elif refs.get("source_payload"):
                _check_general_batch_target(conn, item, refs)
                _verify_general_run(conn, item, refs, proof.get("run_id"))
    decisions, removals, replacement_plan = _check_target_decisions(
        conn, row, confirmed_removals=confirmed_removals, retained_removals=retained_removals, replacements=replacements)
    result = loads_json(row.get("result_json"), {}) or {}
    result["target_decisions"] = decisions
    item_types = {item["asset_key"]: item["asset_type"] for item in desired_items}
    result["replacement_candidate_selections"] = []
    for change in replacement_plan:
        target = fetch_one(conn, "SELECT skill_name,status FROM skills WHERE skill_id=%s", (change["old_skill_id"],))
        result["replacement_candidate_selections"].append(dict(
            skill_id=change["old_skill_id"], label=target["skill_name"], status=target["status"],
            asset_type=item_types[change["asset_key"]]))
    activation_snapshot = {
        "schema_version": "yxdp2_content_activation_snapshot/v1",
        "deployment_id": deployment_id,
        "before": {
            "deployment_id": (current or {}).get("import_id"),
            "release_id": (current or {}).get("release_id"),
            "desired_state_hash": (current or {}).get("desired_state_hash"),
        },
        "after": {"release_id": row["release_id"], "desired_state_hash": row["desired_state_hash"]},
        "items": [
            {
                "asset_type": item["asset_type"],
                "asset_key": item["asset_key"],
                "content_hash": item["content_hash"],
                "target_refs": loads_json(item.get("target_refs_json"), {}) or {},
            }
            for item in desired_items
        ],
        "removals": [item["asset_key"] for item in removals],
        "retained_removals": decisions.get("retained_removals", []),
        "replacements": [],
        "backup_receipt": (result.get("preflight") or {}).get("backup_receipt"),
        "publications": result.get("general_publications") or [],
        "created_at": utc_now_iso(),
    }
    conn.execute(
        """UPDATE skill_asset_imports
           SET status='activating',activation_snapshot_json=%s,result_json=%s,row_version=row_version+1,updated_at=%s
           WHERE import_id=%s""",
        (dumps_json(activation_snapshot), dumps_json(result), utc_now_iso(), deployment_id),
    )
    from app.services.skill_service import publish_version

    ordered = sorted(
        desired_items,
        key=lambda item: 1 if item["family"] == "general_workflow_v2" else 0,
    )
    for item in ordered:
        if item["family"] not in {"general_workflow_v2", "general_skill"}:
            continue
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        if refs.get("unchanged"):
            continue
        if item["family"] == "general_skill" and refs.get("publication", {}).get("stage") == "published":
            _check_general_target(conn, item, refs, published=True)
            continue
        before = _published_versions(conn, refs.get("skill_id"))
        from app.services.skill_reference_scope_service import baseline as reference_baseline
        before_reference = reference_baseline(conn, refs['skill_id']) if item['family'] == 'general_skill' else None
        try:
            publish_version(
                conn,
                str(refs["skill_id"]),
                str(refs["skill_version_id"]),
                f"content release {row['release_id']}",
                user_id=str(row.get("created_by") or "system"),
                is_admin=True,
                caller="content_release_activation",
            )
            if item["family"] == "general_skill":
                _check_general_target(conn, item, refs, published=True)
            elif refs.get("source_payload"):
                _check_general_batch_target(conn, item, refs, published=True)
            if item["family"] == "general_skill" or refs.get("source_payload"):
                activation_snapshot.setdefault("publications", []).append(dict(asset_key=item["asset_key"],
                    before=before, after=refs["skill_version_id"], actor=row.get("created_by"), generation=row["job_generation"],
                    **(dict(before_reference_hash=before_reference['hash'],
                            after_reference_hash=reference_baseline(conn, refs['skill_id'])['hash']) if before_reference else {})))
        except Exception as exc:
            raise ContentReleaseError("content_asset_publish_gate_failed", detail=str(exc)) from exc
    # Derive record wrappers only after exact single publication is verified,
    # including unchanged/reconciled imports. No intermediate commit: successful
    # derivatives join activation; failures roll back only their own SAVEPOINT.
    from app.services.authoring_record_batch_service import reconcile_record_batch_after_publish
    from app.services.patient_record_publish_service import has_encounter_input
    for item in ordered:
        if item["family"] != "general_skill":
            continue
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                            (refs["skill_id"], refs["skill_version_id"]))
        if not version or not has_encounter_input(version):
            continue
        _check_general_target(conn, item, refs, published=True)
        derivation = reconcile_record_batch_after_publish(conn, skill_id=refs["skill_id"],
            version_id=refs["skill_version_id"])
        activation_snapshot.setdefault("record_batch_derivations", []).append(dict(
            asset_key=item["asset_key"], single_version_id=refs["skill_version_id"],
            actor=(fetch_one(conn, 'SELECT owner_user_id FROM skills WHERE skill_id=%s', (refs["skill_id"],)) or {}).get("owner_user_id"),
            **derivation))
        # The derived backlink must leave the imported content proof intact.
        _check_general_target(conn, item, refs, published=True)
    # Lifecycle owner joins this transaction; its default per-action commit is disabled.
    from app.services.skill_lifecycle_service import archive_skill, capture_lifecycle_state
    replaced_ids = set()
    for change in replacement_plan:
        old_id = change["old_skill_id"]
        before = capture_lifecycle_state(conn, old_id)
        archive_skill(conn, old_id, archived_by=activated_by or str(row.get("created_by") or "system"),
                      reason=f"content release {row['release_id']}",
                      replaced_by_skill_id=change["new_skill_id"],
                      replacement_reason=f"content release {row['release_id']} deployment {deployment_id}",
                      commit=False, allow_draft=True)
        activation_snapshot["replacements"].append({**change, "before": before})
        replaced_ids.add(old_id)
    for managed in removals:
        refs = loads_json(managed.get("target_refs_json"), {}) or {}
        if managed["asset_type"] in {"skill", "workflow"} and refs.get("skill_id") not in replaced_ids:
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_id=%s", (refs.get("skill_id"),))
            conn.execute("UPDATE skills SET status='archived',updated_at=%s WHERE skill_id=%s", (utc_now_iso(), refs.get("skill_id")))
        elif managed["asset_type"] == "knowledge" and managed["asset_key"] not in decisions.get("retained_removals", []):
            conn.execute(
                "UPDATE kb_documents SET is_searchable=FALSE,availability_state='archived' WHERE doc_id=%s",
                (refs.get("kb_doc_id"),),
            )
            if refs.get("distilled_document_id"):
                conn.execute(
                    "UPDATE distilled_documents SET status='archived',updated_at=%s WHERE document_id=%s",
                    (utc_now_iso(), refs.get("distilled_document_id")),
                )
        conn.execute(
            """UPDATE content_managed_assets
               SET lifecycle_state='disabled',row_version=row_version+1,updated_at=%s
               WHERE target_environment_key=%s AND asset_type=%s AND asset_key=%s""",
            (utc_now_iso(), row["target_environment_key"], managed["asset_type"], managed["asset_key"]),
        )
    now = utc_now_iso()
    for item in desired_items:
        refs = loads_json(item.get("target_refs_json"), {}) or {}
        conn.execute(
            """INSERT INTO content_managed_assets(
                 target_environment_key,asset_type,asset_key,current_content_hash,target_refs_json,
                 managed_release_id,managed_desired_state_hash,last_import_id,lifecycle_state,
                 row_version,created_at,updated_at
               ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'active',1,%s,%s)
               ON CONFLICT(target_environment_key,asset_type,asset_key) DO UPDATE SET
                 current_content_hash=EXCLUDED.current_content_hash,
                 target_refs_json=EXCLUDED.target_refs_json,
                 managed_release_id=EXCLUDED.managed_release_id,
                 managed_desired_state_hash=EXCLUDED.managed_desired_state_hash,
                 last_import_id=EXCLUDED.last_import_id,
                 lifecycle_state='active',row_version=content_managed_assets.row_version+1,
                 updated_at=EXCLUDED.updated_at""",
            (
                row["target_environment_key"],
                item["asset_type"],
                item["asset_key"],
                item["content_hash"],
                dumps_json(refs),
                row["release_id"],
                row["desired_state_hash"],
                deployment_id,
                now,
                now,
            ),
        )
        conn.execute(
            """UPDATE content_deployment_items SET status='activated',updated_at=%s,
               row_version=row_version+1 WHERE import_id=%s AND asset_type=%s AND asset_key=%s""",
            (now, deployment_id, item["asset_type"], item["asset_key"]),
        )
    conn.execute(
        "UPDATE skill_asset_imports SET is_current=FALSE,row_version=row_version+1 WHERE target_environment_key=%s AND is_current IS TRUE",
        (row["target_environment_key"],),
    )
    conn.execute(
        """UPDATE skill_asset_imports
           SET is_current=TRUE,status='activated_pending_smoke',activation_snapshot_json=%s,
               row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
        (dumps_json(activation_snapshot), now, deployment_id),
    )
    conn.commit()
    return retry_content_deployment_smoke(conn, deployment_id)


def retry_content_deployment_smoke(conn: Any, deployment_id: str) -> dict[str, Any]:
    row = _load_deployment(conn, deployment_id, lock=True)
    status = str(row.get("status") or "")
    if status not in {"activated_pending_smoke", "activated", "activated_degraded"}:
        raise ContentReleaseError("content_smoke_state_invalid", current_state=status, target_step=5)
    smoke = _post_activation_smoke(conn, row)
    result = loads_json(row.get("result_json"), {}) or {}
    result["post_activation_smoke"] = smoke
    if smoke["status"] == "pass":
        receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else None
        if not receipt:
            receipt = _build_activated_receipt(conn, row, smoke=smoke)
        result["receipt"] = receipt
        history = list(result.get("receipt_history") or [])
        if not any(item.get("receipt_id") == receipt["receipt_id"] for item in history if isinstance(item, dict)):
            history.append(receipt)
        result["receipt_history"] = history
        result["receipt_path"] = str(_write_receipt_file(row, receipt))
        result["maintenance"] = {**(result.get("maintenance") or {}), "write_fence_active": False, "ended_at": utc_now_iso()}
        _release_content_write_fence_if_owned(conn, deployment_id)
        next_status = "activated"
        error_code = None
        error_detail = None
    else:
        next_status = "activated_degraded"
        error_code = "post_activation_smoke_failed"
        error_detail = "正式启用已提交，但 smoke 未通过；只能重试 smoke 或进入宿主机恢复"
    conn.execute(
        """UPDATE skill_asset_imports
           SET status=%s,result_json=%s,error_code=%s,error_detail=%s,
               row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
        (next_status, dumps_json(result), error_code, error_detail, utc_now_iso(), deployment_id),
    )
    return get_content_deployment(conn, deployment_id)


def content_deployment_receipt_path(conn: Any, deployment_id: str) -> Path:
    row = _load_deployment(conn, deployment_id)
    result = loads_json(row.get("result_json"), {}) or {}
    receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else None
    if not receipt or receipt.get("receipt_kind") not in {"activated", "restored"}:
        raise ContentReleaseError("target_state_receipt_not_ready")
    if receipt.get("receipt_hash") != _receipt_hash(receipt):
        raise ContentReleaseError("target_state_receipt_hash_mismatch")
    return _write_receipt_file(row, receipt)


def prepare_content_restore_handoff(conn: Any, deployment_id: str) -> Path:
    row = _load_deployment(conn, deployment_id, lock=True)
    general = any(item["family"] == "general_skill" for item in _items(conn, deployment_id))
    if general and str(row.get("status") or "") in _VALIDATION_STATES and any(
            (loads_json(i.get("target_refs_json"), {}) or {}).get("publication", {}).get("stage") == "published"
            for i in _items(conn, deployment_id)):
        _rollback_general_publications(conn, row)
        conn.commit()
        row = _load_deployment(conn, deployment_id, lock=True)
    if str(row.get("status") or "") not in {"activated_degraded", "restore_required"}:
        raise ContentReleaseError("restore_handoff_state_invalid", current_state=str(row.get("status") or ""), target_step=5)
    result = loads_json(row.get("result_json"), {}) or {}
    backup = (result.get("preflight") or {}).get("backup_receipt")
    receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else None
    if not isinstance(backup, dict) or not backup.get("backup_id"):
        raise ContentReleaseError("restore_backup_receipt_missing", category="restore_required")
    from_receipt_id = (receipt or {}).get("receipt_id") or backup.get("current_receipt_id")
    handoff = {
        "schema_version": "yxdp2_content_restore_handoff/v1",
        "handoff_id": str(uuid.uuid4()),
        "target_environment_key": row["target_environment_key"],
        "from_receipt_id": from_receipt_id,
        "from_release_id": row["release_id"],
        "from_desired_state_hash": row["desired_state_hash"],
        "to_backup_id": backup["backup_id"],
        "replacements": (loads_json(row.get("activation_snapshot_json"), {}) or {}).get("replacements", []),
        "to_release_id": backup.get("current_release_id"),
        "to_desired_state_hash": backup.get("current_desired_state_hash"),
        "to_receipt_id": backup.get("current_receipt_id"),
        "backup_manifest_hash": backup.get("manifest_hash"),
        "created_at": utc_now_iso(),
    }
    if not all(handoff.get(key) for key in ("to_release_id", "to_desired_state_hash", "to_receipt_id")):
        raise ContentReleaseError("restore_backup_state_anchor_missing", category="restore_required")
    handoff["handoff_hash"] = sha256_uri(canonical_json_bytes(handoff))
    result["restore_handoff"] = handoff
    conn.execute(
        """UPDATE skill_asset_imports
           SET status='restore_required',result_json=%s,error_code='restore_required',
               error_detail='请由院内宿主机运维执行 restore.sh，重启后上传恢复证据',
               row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
        (dumps_json(result), utc_now_iso(), deployment_id),
    )
    root = Path(str(row["archive_path"])).resolve(strict=True).parent
    path = root / "restore-handoff.json"
    path.write_bytes(canonical_json_bytes(handoff) + b"\n")
    os.chmod(path, 0o600)
    return path


def _evidence_hash(value: Mapping[str, Any], hash_field: str) -> str:
    projected = dict(value)
    projected.pop(hash_field, None)
    return sha256_uri(canonical_json_bytes(projected))


def reconcile_content_restore_evidence(
    conn: Any,
    *,
    target_environment_key: str,
    handoff: Mapping[str, Any],
    backup_receipt: Mapping[str, Any],
    restore_result: Mapping[str, Any],
) -> dict[str, Any]:
    environment = str(target_environment_key or "").strip()
    if environment != str(get_settings().content_environment_key):
        raise ContentReleaseError("restore_target_environment_mismatch")
    handoff = dict(handoff)
    backup = dict(backup_receipt)
    restored = dict(restore_result)
    if handoff.get("schema_version") != "yxdp2_content_restore_handoff/v1":
        raise ContentReleaseError("restore_handoff_schema_unsupported")
    if handoff.get("target_environment_key") != environment:
        raise ContentReleaseError("restore_handoff_environment_mismatch")
    if handoff.get("handoff_hash") != _evidence_hash(handoff, "handoff_hash"):
        raise ContentReleaseError("restore_handoff_hash_mismatch")
    if backup.get("schema_version") != "yxdp2_content_backup_receipt/v1":
        raise ContentReleaseError("restore_backup_receipt_schema_unsupported")
    if backup.get("receipt_hash") != _evidence_hash(backup, "receipt_hash"):
        raise ContentReleaseError("restore_backup_receipt_hash_mismatch")
    if not (
        backup.get("status") == "verified"
        and backup.get("backup_id") == handoff.get("to_backup_id")
        and backup.get("manifest_hash") == handoff.get("backup_manifest_hash")
        and backup.get("target_environment_key") == environment
    ):
        raise ContentReleaseError("restore_backup_receipt_mismatch")
    if not (
        restored.get("schema_version") == "yxdp2_restore_result/v1"
        and restored.get("status") == "success"
        and restored.get("backup_id") == handoff.get("to_backup_id")
        and restored.get("target_environment_key") == environment
        and restored.get("handoff_hash") == handoff.get("handoff_hash")
        and restored.get("backup_manifest_hash") == backup.get("manifest_hash")
    ):
        raise ContentReleaseError("restore_result_invalid")
    declared_restore_hash = restored.get("restore_result_hash")
    if declared_restore_hash and declared_restore_hash != _evidence_hash(restored, "restore_result_hash"):
        raise ContentReleaseError("restore_result_hash_mismatch")

    current = fetch_one(
        conn,
        """SELECT * FROM skill_asset_imports
           WHERE target_environment_key=%s AND is_current IS TRUE FOR UPDATE""",
        (environment,),
    )
    if not current:
        raise ContentReleaseError("restored_current_state_missing")
    current_result = loads_json(current.get("result_json"), {}) or {}
    current_receipt = current_result.get("receipt") if isinstance(current_result.get("receipt"), dict) else {}
    if not all(
        (
            current.get("release_id") == handoff.get("to_release_id"),
            current.get("desired_state_hash") == handoff.get("to_desired_state_hash"),
            current_receipt.get("receipt_id") == handoff.get("to_receipt_id"),
            backup.get("current_release_id") == current.get("release_id"),
            backup.get("current_desired_state_hash") == current.get("desired_state_hash"),
            backup.get("current_receipt_id") == current_receipt.get("receipt_id"),
        )
    ):
        raise ContentReleaseError("restored_live_state_mismatch")
    _restore_replacements(conn, handoff.get("replacements") or [])
    smoke = _post_activation_smoke(conn, current)
    if smoke.get("status") != "pass":
        raise ContentReleaseError("restored_state_smoke_failed", category="restore_required")
    receipt = {
        "schema_version": CONTENT_RECEIPT_SCHEMA_VERSION,
        "receipt_id": str(uuid.uuid4()),
        "receipt_kind": "restored",
        "target_environment_key": environment,
        "from_receipt_id": handoff.get("from_receipt_id"),
        "release_id": current.get("release_id"),
        "deployment_id": current.get("import_id"),
        "desired_state_hash": current.get("desired_state_hash"),
        "manifest_hash": current.get("manifest_hash"),
        "package_hash": current.get("package_hash"),
        "handoff_hash": handoff.get("handoff_hash"),
        "backup_receipt_hash": _evidence_hash(backup, "receipt_hash"),
        "restore_result_hash": declared_restore_hash or _evidence_hash(restored, "restore_result_hash"),
        "restored_at": utc_now_iso(),
        "smoke": smoke,
    }
    receipt["receipt_hash"] = _receipt_hash(receipt)
    history = [item for item in (current_result.get("receipt_history") or []) if isinstance(item, dict)]
    history.append(receipt)
    current_result.update(
        {
            "receipt": receipt,
            "receipt_history": history,
            "restore_reconciliation": {
                "handoff_hash": handoff.get("handoff_hash"),
                "backup_id": backup.get("backup_id"),
                "restore_result_hash": receipt["restore_result_hash"],
                "validated_at": utc_now_iso(),
            },
            "maintenance": {
                **(current_result.get("maintenance") or {}),
                "write_fence_active": False,
                "ended_at": utc_now_iso(),
            },
        }
    )
    _release_content_write_fence_if_owned(conn, str(current["import_id"]))
    conn.execute(
        """UPDATE skill_asset_imports
           SET status='activated',result_json=%s,error_code=NULL,error_detail=NULL,
               row_version=row_version+1,updated_at=%s WHERE import_id=%s""",
        (dumps_json(current_result), utc_now_iso(), current["import_id"]),
    )
    _write_receipt_file(current, receipt)
    return get_content_deployment(conn, str(current["import_id"]))


def _verified_state_receipt(result: Mapping[str, Any]) -> dict[str, Any]:
    receipt = result.get("receipt")
    if not isinstance(receipt, dict) or receipt.get("receipt_hash") != _receipt_hash(receipt):
        raise ContentReleaseError("target_state_receipt_not_ready")
    return receipt


def get_content_environment_state_receipt(conn: Any, target_environment_key: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT result_json FROM skill_asset_imports
           WHERE target_environment_key=%s AND is_current IS TRUE""",
        (target_environment_key,),
    )
    if not row:
        raise ContentReleaseError("content_environment_state_missing")
    return _verified_state_receipt(loads_json(row.get("result_json"), {}) or {})


def _release_receipt_summary(row: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any] | None:
    try:
        receipt = _verified_state_receipt(result)
    except ContentReleaseError:
        return None

    kind = receipt.get("receipt_kind")
    time_field = {"activated": "activated_at", "restored": "restored_at"}.get(kind)
    if (
        not time_field
        or not row.get("release_id")
        or not row.get("desired_state_hash")
        or receipt.get("target_environment_key") != row.get("target_environment_key")
        or receipt.get("deployment_id") != row.get("import_id")
        or receipt.get("release_id") != row["release_id"]
        or receipt.get("desired_state_hash") != row["desired_state_hash"]
        or not isinstance(receipt.get("smoke"), dict)
        or receipt["smoke"].get("status") != "pass"
    ):
        return None

    timestamp = receipt.get(time_field)
    if not isinstance(timestamp, str):
        return None
    try:
        if datetime.fromisoformat(timestamp.replace("Z", "+00:00")).tzinfo is None:
            return None
    except ValueError:
        return None
    return {"release_id": row["release_id"], "receipt_kind": kind, time_field: timestamp}


def get_current_content_release(conn: Any, target_environment_key: str) -> dict[str, Any]:
    """Read the release pointer and maintenance state in the same statement snapshot."""
    rows = fetch_all(
        conn,
        """WITH current_rows AS (
               SELECT import_id, target_environment_key, release_id, desired_state_hash,
                      status, result_json, activation_snapshot_json
               FROM skill_asset_imports
               WHERE target_environment_key=%s AND is_current IS TRUE
               LIMIT 2
           ), fence AS (
               SELECT COALESCE((
                   SELECT setting_value_json::jsonb FROM system_settings
                   WHERE setting_key='content_release_write_fence'
               ), '{}'::jsonb) AS value
           )
           SELECT current_rows.*, fence.value->'active' = 'true'::jsonb AS fence_active,
                  owner.status AS fence_status, owner.target_environment_key AS fence_environment,
                  previous.import_id AS previous_id, previous.release_id AS previous_release_id,
                  previous.desired_state_hash AS previous_state_hash, previous.result_json AS previous_result
           FROM fence
           LEFT JOIN current_rows ON TRUE
           LEFT JOIN skill_asset_imports AS owner ON owner.import_id=fence.value->>'deployment_id'
           LEFT JOIN skill_asset_imports AS previous
               ON previous.import_id=(current_rows.activation_snapshot_json::jsonb #>> '{before,deployment_id}')
               AND previous.target_environment_key=current_rows.target_environment_key""",
        (target_environment_key,),
    )
    summary = {"target_environment_key": target_environment_key, "status": "unconfirmed"}
    if len(rows) != 1:
        return summary

    row = rows[0]
    result = loads_json(row.get("result_json"), {}) or {}
    receipt = _release_receipt_summary(row, result)
    last_confirmed = receipt
    if last_confirmed is None and row.get("previous_id"):
        previous = {
            "import_id": row["previous_id"],
            "target_environment_key": target_environment_key,
            "release_id": row["previous_release_id"],
            "desired_state_hash": row["previous_state_hash"],
        }
        last_confirmed = _release_receipt_summary(previous, loads_json(row["previous_result"], {}) or {})

    status = row.get("status")
    fence_status = row.get("fence_status") if row.get("fence_active") else None
    if row.get("fence_active") and row.get("fence_environment") != target_environment_key:
        return summary
    if "restore_required" in (status, fence_status):
        summary["status"] = "restore_required"
    elif "activated_degraded" in (status, fence_status):
        summary["status"] = "check_failed"
    elif row.get("fence_active") or status == "activated_pending_smoke":
        summary["status"] = "changing"
    elif not row.get("import_id"):
        summary["status"] = "empty"
    elif status == "activated" and receipt:
        after_activation = result.get("post_activation_smoke")
        if receipt["receipt_kind"] == "restored" or after_activation is None or (
            isinstance(after_activation, dict) and after_activation.get("status") == "pass"
        ):
            return {**summary, "status": "confirmed", "release": receipt}
        summary["status"] = "check_failed"

    if last_confirmed:
        summary["last_confirmed_release"] = last_confirmed
    return summary
