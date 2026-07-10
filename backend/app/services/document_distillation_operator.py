from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one, get_conn
from app.services import document_distillation_workbench as workbench
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    build_approved_source_grounding_candidates,
    export_knowledge_item_reviewer_pack,
    import_workbench_run_to_knowledge_staging,
)


ROOT = Path(__file__).resolve().parents[3]


def _status_error_code(exc: Exception) -> str:
    """Return a stable status code without exposing paths or source content."""
    if isinstance(exc, FileNotFoundError):
        return "file_missing"
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, (IsADirectoryError, NotADirectoryError)):
        return "path_invalid"
    if isinstance(exc, json.JSONDecodeError):
        return "json_invalid"
    if isinstance(exc, UnicodeError):
        return "text_decode_failed"
    if isinstance(exc, (AssertionError, ValueError)):
        return "contract_invalid"
    return "operation_failed"


def inspect_distillation_run(
    run_dir: str | Path,
    *,
    collection_id: str | None = None,
    include_db: bool = True,
    conn: Any | None = None,
) -> dict[str, Any]:
    """Return a redacted operator status snapshot for a workbench run."""
    run_path = _resolve(run_dir)
    status: dict[str, Any] = {
        "run_dir": _rel(run_path),
        "source_id": "",
        "source_doc_type": "",
        "source_manifest_exists": False,
        "source_packet_exists": False,
        "prompt_exists": False,
        "raw_output_exists": False,
        "receipt_exists": False,
        "receipt_valid": False,
        "parsed_artifacts_exist": False,
        "reviewer_decisions_exist": False,
        "go_qualified": None,
        "collection_id": collection_id or "",
        "collection_exists": False,
        "collection_status": "",
        "collection_stale": None,
        "items_by_review_status": {},
        "source_grounding_ready": False,
        "next_action": "create_source_manifest",
        "blocking_reasons": [],
    }

    manifest_path = run_path / "source_manifest.json"
    status["source_manifest_exists"] = manifest_path.exists()
    manifest_raw = _load_json_if_exists(manifest_path)
    source_id = _text(manifest_raw.get("source_id") if isinstance(manifest_raw, dict) else "")
    if source_id:
        status["source_id"] = source_id
        status["source_doc_type"] = _text(manifest_raw.get("source_doc_type"))

    manifest: dict[str, Any] | None = None
    manifest_error = ""
    if manifest_path.exists():
        try:
            manifest = workbench.load_manifest(run_path)
            status["source_id"] = _text(manifest.get("source_id"))
            status["source_doc_type"] = _text(manifest.get("source_doc_type"))
        except Exception as exc:  # noqa: BLE001 - status should report, not crash
            manifest_error = _status_error_code(exc)
            status["blocking_reasons"].append(f"source_manifest_invalid:{manifest_error}")

    source_manifest = manifest if manifest is not None else (manifest_raw if isinstance(manifest_raw, dict) else {})
    status["source_packet_exists"] = _manifest_path_exists(source_manifest, "source_packet_path")
    status["prompt_exists"] = _manifest_path_exists(source_manifest, "prompt_path")

    if status["source_id"]:
        raw_path = workbench.raw_output_path(run_path, status["source_id"])
        receipt_path = workbench.raw_receipt_path(run_path, status["source_id"])
        reviewer_path = workbench.reviewer_decisions_path(run_path, status["source_id"])
        status["raw_output_exists"] = raw_path.exists()
        status["receipt_exists"] = receipt_path.exists()
        status["reviewer_decisions_exist"] = reviewer_path.exists()

    receipt_error = ""
    if manifest is not None and status["raw_output_exists"] and status["receipt_exists"]:
        try:
            workbench.validate_raw_receipt(run_path, manifest)
            status["receipt_valid"] = True
        except Exception as exc:  # noqa: BLE001
            receipt_error = _status_error_code(exc)
            status["blocking_reasons"].append(f"receipt_invalid:{receipt_error}")

    status["parsed_artifacts_exist"] = workbench.parsed_artifacts_exist(run_path)

    quality: dict[str, Any] | None = None
    validation_error = ""
    can_validate_read_only = (
        manifest is not None
        and status["receipt_valid"]
        and status["parsed_artifacts_exist"]
        and status["reviewer_decisions_exist"]
    )
    if can_validate_read_only:
        try:
            quality = workbench.validate_pack(run_path, write_artifacts=False)
            status["go_qualified"] = bool(quality.get("go_qualified"))
            if not status["go_qualified"]:
                status["blocking_reasons"].extend(_quality_blocking_reasons(quality))
        except Exception as exc:  # noqa: BLE001
            validation_error = _status_error_code(exc)
            status["blocking_reasons"].append(f"validation_failed:{validation_error}")

    if include_db and collection_id:
        if conn is None:
            with get_conn() as opened:
                _add_collection_status(opened, status, collection_id)
                opened.rollback()
        else:
            _add_collection_status(conn, status, collection_id)

    status["next_action"] = _next_action(status, manifest_error=manifest_error, receipt_error=receipt_error, validation_error=validation_error)
    return status


def run_operator_step(
    step: str,
    run_dir: str | Path,
    *,
    source_manifest: str | Path | None = None,
    model_profile: str | Path | None = None,
    model_or_agent: str | None = None,
    distiller_session_id: str | None = None,
    capture_method: str | None = None,
    post_edited: bool | None = None,
    collection_id: str | None = None,
    decision_pack: dict[str, Any] | None = None,
    query: str | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    run_path = _resolve(run_dir)
    if step == "status":
        return inspect_distillation_run(run_path, collection_id=collection_id)
    if step == "prepare":
        return workbench.prepare_run(
            run_path,
            source_manifest_path=_resolve(source_manifest) if source_manifest else None,
            model_profile_path=_resolve(model_profile) if model_profile else None,
        )
    if step == "seal":
        return workbench.seal_raw_receipt(
            run_path,
            model_or_agent=model_or_agent,
            distiller_session_id=distiller_session_id,
            capture_method=capture_method,
            post_edited=post_edited,
        )
    if step == "parse":
        artifacts = workbench.parse_raw(run_path)
        return {"item_count": len(artifacts.get("knowledge_items") or [])}
    if step == "review-pack":
        artifacts = workbench.ensure_parsed_artifacts(run_path)
        return {"reviewer_pack_count": len(artifacts.get("reviewer_pack") or [])}
    if step == "validate":
        quality = workbench.validate_pack(run_path)
        return _redact_quality_report(quality)
    if step == "summary":
        quality = workbench.validate_pack(run_path)
        return _redact_quality_report(quality)
    if step == "import-staging":
        return _run_import_staging(run_path, collection_id=collection_id, apply=apply)
    if step == "export-db-review-pack":
        if not collection_id:
            raise ValueError("collection_id_required")
        with get_conn() as conn:
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            conn.rollback()
        return _redact_reviewer_pack(pack)
    if step == "apply-review":
        if not decision_pack:
            raise ValueError("decision_pack_required")
        return _run_apply_review(decision_pack, apply=apply)
    if step == "query-source-grounding":
        if not collection_id:
            raise ValueError("collection_id_required")
        with get_conn() as conn:
            candidates = build_approved_source_grounding_candidates(conn, collection_id, query=query or "", limit=5)
            conn.rollback()
        return _redact_source_grounding_report(collection_id, query or "", candidates)
    raise ValueError(f"unknown_operator_step:{step}")


def write_json(path: str | Path, payload: Any) -> None:
    output_path = _resolve(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _run_import_staging(run_path: Path, *, collection_id: str | None, apply: bool) -> dict[str, Any]:
    committed = False
    rolled_back = False
    with get_conn() as conn:
        try:
            report = import_workbench_run_to_knowledge_staging(
                conn,
                run_path,
                collection_id=collection_id,
                dry_run=False,
            )
            if apply:
                conn.commit()
                committed = True
            else:
                conn.rollback()
                rolled_back = True
                report["writes_db"] = False
        except Exception:
            conn.rollback()
            raise
    return _redact_import_report(report, committed=committed, rolled_back=rolled_back)


def _run_apply_review(decision_pack: dict[str, Any], *, apply: bool) -> dict[str, Any]:
    committed = False
    rolled_back = False
    with get_conn() as conn:
        try:
            report = apply_knowledge_item_review_decisions(conn, decision_pack, dry_run=not apply)
            if apply:
                conn.commit()
                committed = True
            else:
                conn.rollback()
                rolled_back = True
        except Exception:
            conn.rollback()
            raise
    payload = _redact_apply_review_report(report)
    payload["committed"] = committed
    payload["rolled_back"] = rolled_back
    payload["writes_db"] = committed
    return payload


def _add_collection_status(conn: Any, status: dict[str, Any], collection_id: str) -> None:
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        status["collection_exists"] = False
        return
    status["collection_exists"] = True
    status["collection_status"] = _text(collection.get("status"))
    status["collection_stale"] = bool(collection.get("stale"))
    rows = fetch_all(
        conn,
        "SELECT review_status, count(*) AS count FROM knowledge_items WHERE collection_id = %s GROUP BY review_status",
        (collection_id,),
    )
    status["items_by_review_status"] = {
        _text(row.get("review_status")): int(row.get("count") or 0)
        for row in rows
    }
    candidates = build_approved_source_grounding_candidates(conn, collection_id, query="", limit=1)
    status["source_grounding_ready"] = bool(candidates)


def _next_action(status: dict[str, Any], *, manifest_error: str, receipt_error: str, validation_error: str) -> str:
    if not status["source_manifest_exists"]:
        return "create_source_manifest"
    if manifest_error:
        return "blocked"
    if not status["source_packet_exists"] or not status["prompt_exists"]:
        return "prepare_prompt"
    if not status["raw_output_exists"]:
        return "capture_raw_output"
    if not status["receipt_exists"] or receipt_error or not status["receipt_valid"]:
        return "seal_raw_output"
    if not status["parsed_artifacts_exist"]:
        return "parse_raw_output"
    if not status["reviewer_decisions_exist"]:
        return "create_reviewer_decisions"
    if validation_error:
        return "blocked"
    if status["go_qualified"] is False:
        return "remediate_validation"
    if status["go_qualified"] is not True:
        return "validate_pack"
    if not status.get("collection_exists"):
        return "import_staging"
    if status.get("source_grounding_ready"):
        return "query_source_grounding"
    items_by_review = status.get("items_by_review_status") or {}
    if int(items_by_review.get("approved") or 0) <= 0:
        return "export_db_reviewer_pack"
    if int(items_by_review.get("pending") or 0) > 0 or int(items_by_review.get("needs_revision") or 0) > 0:
        return "apply_db_review_decisions"
    return "done"


def _quality_blocking_reasons(quality: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    hard_gates = quality.get("hard_gates") if isinstance(quality.get("hard_gates"), dict) else {}
    if float(hard_gates.get("missing_source_ref_rate_for_accepted_non_archival") or 0) != 0:
        reasons.append("missing_source_ref_for_accepted_non_archival")
    if int(hard_gates.get("wrong_evidence_accepted_count") or 0) != 0:
        reasons.append("wrong_evidence_accepted")
    if int(hard_gates.get("support_only_hard_finding_violation_count") or 0) != 0:
        reasons.append("support_only_hard_finding_violation")
    thresholds = quality.get("go_thresholds") if isinstance(quality.get("go_thresholds"), dict) else {}
    if float(quality.get("unsupported_claim_rate") or 0) > float(thresholds.get("unsupported_claim_rate_max") or 1):
        reasons.append("unsupported_claim_rate_above_threshold")
    if float(quality.get("accepted_rate") or 0) < float(thresholds.get("accepted_rate_min") or 0):
        reasons.append("accepted_rate_below_threshold")
    soft = quality.get("soft_thresholds") if isinstance(quality.get("soft_thresholds"), dict) else {}
    expected_representativeness = thresholds.get("excerpt_representativeness")
    if expected_representativeness and soft.get("excerpt_representativeness") != expected_representativeness:
        reasons.append("excerpt_representativeness_below_threshold")
    return reasons or ["go_qualified_false"]


def _redact_quality_report(quality: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "document_distillation_operator_quality_report/v1",
        "source_id": quality.get("source_id"),
        "source_doc_type": quality.get("source_doc_type"),
        "single_document_real_run": quality.get("single_document_real_run"),
        "cross_document_generality": quality.get("cross_document_generality"),
        "raw_pdf_ingestion_proven": quality.get("raw_pdf_ingestion_proven"),
        "parsed_item_count": quality.get("parsed_item_count"),
        "accepted_count": quality.get("accepted_count"),
        "revise_count": quality.get("revise_count"),
        "reject_count": quality.get("reject_count"),
        "accepted_rate": quality.get("accepted_rate"),
        "unsupported_claim_rate": quality.get("unsupported_claim_rate"),
        "item_type_counts": quality.get("item_type_counts"),
        "lane_counts": quality.get("lane_counts"),
        "hard_gates": quality.get("hard_gates"),
        "soft_thresholds": quality.get("soft_thresholds"),
        "go_thresholds": quality.get("go_thresholds"),
        "go_qualified": quality.get("go_qualified"),
        "limits": quality.get("limits"),
        "provenance_attestation": {
            "prompt_hash": quality.get("prompt_hash"),
            "source_packet_hash": quality.get("source_packet_hash"),
            "raw_output_hash": quality.get("raw_output_hash"),
            "distiller_session_id": quality.get("distiller_session_id"),
            "reviewer_session_id": quality.get("reviewer_session_id"),
            "model_or_agent_used": quality.get("model_or_agent_used"),
            "reviewer_id": quality.get("reviewer_id"),
        },
        "redacted": True,
    }


def _redact_import_report(report: dict[str, Any], *, committed: bool, rolled_back: bool) -> dict[str, Any]:
    return {
        "schema_version": "document_distillation_operator_import_report/v1",
        "writes_db": bool(report.get("writes_db")) and committed,
        "committed": committed,
        "rolled_back": rolled_back,
        "collection_id": report.get("collection_id"),
        "source_manifest_id": report.get("source_manifest_id"),
        "source_id": report.get("source_id"),
        "source_doc_type": report.get("source_doc_type"),
        "workbench_source_doc_type": report.get("workbench_source_doc_type"),
        "canonical_item_count": report.get("canonical_item_count"),
        "importable_item_count": report.get("importable_item_count"),
        "skipped_workbench_rejected_count": report.get("skipped_workbench_rejected_count"),
        "skipped_workbench_merge_count": report.get("skipped_workbench_merge_count"),
        "skipped_missing_decision_count": report.get("skipped_missing_decision_count"),
        "item_count": report.get("item_count"),
        "capsule_count": report.get("capsule_count"),
        "items_by_execution_class": report.get("items_by_execution_class"),
        "items_by_review_status": report.get("items_by_review_status"),
        "items_by_type": report.get("items_by_type"),
        "capsules_by_review_status": report.get("capsules_by_review_status"),
        "preserved_review_status": report.get("preserved_review_status") or [],
        "review_status_note": "Counts may include pre-existing review_status preserved by idempotent re-import when the collection already exists.",
        "rule_assets_inserted": report.get("rule_assets_inserted"),
        "rule_collections_inserted": report.get("rule_collections_inserted"),
        "content_hash": report.get("content_hash"),
        "redacted": True,
    }


def _redact_reviewer_pack(pack: dict[str, Any]) -> dict[str, Any]:
    collection = pack.get("collection") if isinstance(pack.get("collection"), dict) else {}
    items = []
    for item in pack.get("items") or []:
        if not isinstance(item, dict):
            continue
        refs = []
        for ref in item.get("source_refs") or []:
            if not isinstance(ref, dict):
                continue
            refs.append(
                {
                    "doc_id": ref.get("doc_id"),
                    "doc_title": ref.get("doc_title"),
                    "source_chunk_id": ref.get("source_chunk_id"),
                    "page_no": ref.get("page_no"),
                    "section_hash": _hash_text(ref.get("section")),
                    "quote_hash": ref.get("quote_hash"),
                }
            )
        items.append(
            {
                "item_id": item.get("item_id"),
                "stable_item_key": item.get("stable_item_key"),
                "source_manifest_id": item.get("source_manifest_id"),
                "item_type": item.get("item_type"),
                "review_status": item.get("review_status"),
                "max_execution_class": item.get("max_execution_class"),
                "candidate_executable_pending_review": item.get("candidate_executable_pending_review"),
                "normalization_status": item.get("normalization_status"),
                "quality_flags": item.get("quality_flags"),
                "source_type_counts": item.get("source_type_counts"),
                "source_refs": refs,
                "capsules": [
                    {
                        "capsule_id": capsule.get("capsule_id"),
                        "review_status": capsule.get("review_status"),
                        "extraction_status": capsule.get("extraction_status"),
                        "quote_hash": capsule.get("quote_hash"),
                    }
                    for capsule in item.get("capsules") or []
                    if isinstance(capsule, dict)
                ],
                "review_lane": item.get("review_lane"),
                "drift_guard": item.get("drift_guard"),
            }
        )
    return {
        "schema_version": "document_distillation_operator_reviewer_pack/v1",
        "collection": collection,
        "grouped_item_counts": pack.get("grouped_item_counts"),
        "items": items,
        "redacted": True,
    }


def _redact_apply_review_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "document_distillation_operator_review_apply_report/v1",
        "dry_run": report.get("dry_run"),
        "collection_id": report.get("collection_id"),
        "source_manifest_id": report.get("source_manifest_id"),
        "reviewer_user_id": report.get("reviewer_user_id"),
        "applied": report.get("applied") or [],
        "would_apply": report.get("would_apply") or [],
        "blocked": report.get("blocked") or [],
        "skipped": report.get("skipped") or [],
        "applied_count": report.get("applied_count"),
        "would_apply_count": report.get("would_apply_count"),
        "blocked_count": report.get("blocked_count"),
        "skipped_count": report.get("skipped_count"),
        "rule_assets_written": report.get("rule_assets_written"),
        "rule_collections_written": report.get("rule_collections_written"),
        "redacted": True,
    }


def _redact_source_grounding_report(collection_id: str, query: str, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    redacted = []
    for candidate in candidates:
        refs = []
        for ref in candidate.get("source_refs") or []:
            if not isinstance(ref, dict):
                continue
            refs.append(
                {
                    "doc_id": ref.get("doc_id"),
                    "doc_title": ref.get("doc_title"),
                    "source_chunk_id": ref.get("source_chunk_id"),
                    "page_no": ref.get("page_no"),
                    "section_hash": _hash_text(ref.get("section")),
                    "quote_hash": ref.get("quote_hash"),
                }
            )
        redacted.append(
            {
                "item_id": candidate.get("item_id"),
                "collection_id": candidate.get("collection_id"),
                "item_type": candidate.get("item_type"),
                "claim_hash": _hash_text(candidate.get("claim_text")),
                "source_refs": refs,
                "can_emit_hard_finding": False,
                "consumer_surface": "source_grounding",
                "review_status": candidate.get("review_status"),
                "max_execution_class": candidate.get("max_execution_class"),
                "score": candidate.get("score"),
            }
        )
    return {
        "schema_version": "document_distillation_operator_source_grounding_report/v1",
        "collection_id": collection_id,
        "query": query,
        "item_count": len(redacted),
        "results": redacted,
        "hard_findings_emitted": 0,
        "rule_assets_written": 0,
        "rule_collections_written": 0,
        "writes_db": False,
        "redacted": True,
    }


def _manifest_path_exists(manifest: dict[str, Any], key: str) -> bool:
    value = _text(manifest.get(key))
    if not value:
        return False
    return _resolve(value).exists()


def _load_json_if_exists(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _resolve(path: str | Path) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _hash_text(value: Any) -> str:
    return "sha256:" + hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()
