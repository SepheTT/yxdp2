from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.database import fetch_one
from app.services import document_distillation_workbench as workbench
from app.services.document_distillation_lifecycle_service import (
    activate_version,
    get_document,
    mark_in_review,
    register_version,
)
from app.services.document_distillation_pipeline import (
    SCOPE_ARTIFACT_MODE,
    human_decision_progress,
    load_manifest,
    validate_scope_run,
)
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    build_approved_source_grounding_candidates,
    export_knowledge_item_reviewer_pack,
    import_workbench_run_to_knowledge_staging,
)


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def reviewed_decisions_hash(run_dir: Path, manifest: dict[str, Any] | None = None) -> str:
    manifest = manifest or load_manifest(run_dir)
    path = workbench.reviewer_decisions_path(run_dir, str(manifest["source_id"]))
    if not path.is_file():
        return ""
    return _canonical_hash(json.loads(path.read_text(encoding="utf-8")))


def _coverage_inputs(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    coverage = json.loads((run_dir / "coverage_ledger.json").read_text(encoding="utf-8"))
    return scope, coverage


def publish_reviewed_distillation_version(
    conn: Any,
    *,
    document_id: str,
    run_dir: Path,
    actor_user_id: str,
    expected_current_version_id: str | None = None,
    expected_scope_hash: str | None = None,
    expected_decisions_hash: str | None = None,
) -> dict[str, Any]:
    """Publish accepted workbench decisions as one atomic current document version."""
    document = get_document(conn, document_id, lock=True)
    manifest = load_manifest(run_dir)
    governance = manifest.get("document_governance")
    if not isinstance(governance, dict) or str(governance.get("document_id") or "") != document_id:
        raise ValueError("distilled_run_document_mismatch")
    if manifest.get("artifact_mode") != SCOPE_ARTIFACT_MODE:
        raise ValueError("legacy_coverage_unproven")
    scope, coverage = _coverage_inputs(run_dir)
    scope_hash = str(scope.get("scope_hash") or "")
    if expected_scope_hash is not None and expected_scope_hash != scope_hash:
        raise ValueError("distilled_publish_scope_drift")
    if coverage.get("review_ready") is not True:
        raise ValueError("coverage_not_review_ready")
    progress = human_decision_progress(run_dir)
    if progress.get("complete") is not True or int(progress.get("accepted_count") or 0) <= 0:
        raise ValueError("human_decisions_incomplete")
    quality = validate_scope_run(run_dir)
    if quality.get("go_qualified") is not True:
        raise ValueError("workbench_pack_not_go_qualified")
    decisions_hash = reviewed_decisions_hash(run_dir, manifest)
    if expected_decisions_hash is not None and expected_decisions_hash != decisions_hash:
        raise ValueError("distilled_publish_decision_drift")
    config_hash = _canonical_hash(
        {
            "model_id": manifest.get("model_id"),
            "reviewer_model_id": manifest.get("reviewer_model_id"),
            "prompt_version": manifest.get("prompt_version"),
            "review_prompt_version": manifest.get("review_prompt_version"),
            "parse_strategy": manifest.get("parse_strategy"),
            "decisions_hash": decisions_hash,
        }
    )

    current = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current' FOR UPDATE",
        (document_id,),
    )
    current_id = str((current or {}).get("version_id") or "") or None
    if expected_current_version_id is not None and expected_current_version_id != current_id:
        raise ValueError("distilled_version_expected_current_mismatch")

    existing = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND run_id=%s FOR UPDATE",
        (document_id, run_dir.name),
    )
    if existing:
        if existing.get("lifecycle_status") == "current":
            if str(existing.get("distillation_config_hash") or "") != config_hash:
                raise ValueError("distilled_publish_decision_drift")
            collection = fetch_one(
                conn,
                "SELECT content_hash FROM knowledge_item_collections WHERE collection_id=%s",
                (existing["collection_id"],),
            ) or {}
            if str(collection.get("content_hash") or "") != str(existing.get("collection_content_hash") or ""):
                raise ValueError("distilled_version_content_hash_drift")
            return {
                "document_id": document_id,
                "version_id": existing["version_id"],
                "version_number": existing["version_number"],
                "collection_id": existing["collection_id"],
                "accepted_count": int(progress.get("accepted_count") or 0),
                "decisions_hash": decisions_hash,
                "already_applied": True,
                "current": True,
            }
        raise ValueError("distilled_run_already_registered")

    imported = import_workbench_run_to_knowledge_staging(
        conn,
        run_dir,
        owner_user_id=actor_user_id,
        dry_run=False,
        accepted_subset=True,
    )
    collection_id = str(imported["collection_id"])
    pack = export_knowledge_item_reviewer_pack(conn, collection_id)
    items = list(pack.get("items") or [])
    if len(items) != int(progress.get("accepted_count") or 0):
        raise ValueError("distilled_publish_accepted_count_mismatch")
    source_manifest_id = str((pack.get("collection") or {}).get("source_manifest_id") or imported["source_manifest_id"])
    decision_pack = {
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "reviewer_user_id": actor_user_id,
        "decisions": [
            {
                "item_id": item["item_id"],
                "decision": "approved",
                "review_note": "Accepted in document content review; support-only.",
                "expected_collection_id": collection_id,
                "expected_source_manifest_id": source_manifest_id,
                "expected_item_hash": (item.get("drift_guard") or {}).get("item_hash"),
                "expected_source_refs_hash": (item.get("drift_guard") or {}).get("source_refs_hash"),
            }
            for item in items
        ],
    }
    review = apply_knowledge_item_review_decisions(conn, decision_pack, dry_run=False)
    if int(review.get("blocked_count") or 0) or int(review.get("applied_count") or 0) != len(items):
        raise ValueError("distilled_publish_knowledge_review_blocked")
    if not build_approved_source_grounding_candidates(conn, collection_id, limit=1):
        raise ValueError("distilled_version_no_consumable_items")

    metrics = coverage.get("metrics") if isinstance(coverage.get("metrics"), dict) else {}
    structure_blockers = sum(
        int(metrics.get(key) or 0)
        for key in ("needs_structure_review_count", "coverage_blocked_count", "blocked_needs_human_count")
    )
    unsupported_tables = int(metrics.get("unsupported_table_count") or 0)
    version = register_version(
        conn,
        document_id=document_id,
        run_id=run_dir.name,
        collection_id=collection_id,
        source_manifest_id=source_manifest_id,
        source_file_sha256=str(manifest.get("source_file_sha256") or ""),
        scope_hash=scope_hash,
        distillation_config_hash=config_hash,
        coverage_complete=True,
        structure_blocker_count=structure_blockers,
        unsupported_table_count=unsupported_tables,
        parent_version_id=str(governance.get("parent_version_id") or "") or current_id,
        created_by=actor_user_id,
        operation_id=f"publish-reviewed:{run_dir.name}:{decisions_hash}",
    )
    mark_in_review(conn, document_id, str(version["version_id"]), actor=actor_user_id)
    activated = activate_version(
        conn,
        document_id,
        str(version["version_id"]),
        actor=actor_user_id,
        reason="publish reviewed document knowledge",
        expected_current_version_id=current_id,
    )
    return {
        "document_id": document_id,
        "document_title": document.get("title"),
        "version_id": activated["version_id"],
        "version_number": activated["version_number"],
        "collection_id": collection_id,
        "source_manifest_id": source_manifest_id,
        "collection_content_hash": activated.get("collection_content_hash"),
        "accepted_count": len(items),
        "decisions_hash": decisions_hash,
        "already_applied": False,
        "current": True,
    }
