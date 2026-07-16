from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.document_distillation_lifecycle_service import list_versions
from app.services.document_distillation_pipeline import (
    DocumentDistillationError,
    human_decision_progress,
    load_manifest,
    redacted_status,
)


def _task_label(status: dict[str, Any], feedback_count: int) -> str:
    if feedback_count:
        return "处理反馈"
    action = str(status.get("next_action") or "")
    return {
        "preflight": "开始预检",
        "confirm_scope": "确认蒸馏范围",
        "start": "开始蒸馏",
        "refresh": "等待蒸馏完成",
        "review_content": "审核候选内容",
        "remediate_coverage": "处理覆盖阻断",
        "validate_pack": "校验蒸馏结果",
        "import_staging": "发布审核结果",
        "done": "查看当前版本",
        "retry": "处理运行失败",
        "legacy_coverage_unproven": "按当前流程重新蒸馏",
    }.get(action, "查看文档")


def _read_run(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    status = redacted_status(run_dir)
    governance = manifest.get("document_governance")
    if not isinstance(governance, dict):
        governance = {}
    progress: dict[str, Any] = {}
    try:
        progress = human_decision_progress(run_dir)
    except Exception:  # noqa: BLE001 - a partial run is still listable
        progress = {}
    return {
        "run_id": run_dir.name,
        "document_id": str(governance.get("document_id") or "") or None,
        "source_file_id": str(manifest.get("source_file_id") or "") or None,
        "parse_strategy": str(manifest.get("parse_strategy") or "fast"),
        "source_title": str(manifest.get("source_title") or run_dir.name),
        "source_authority": str(manifest.get("source_authority") or "unknown"),
        "source_doc_type": str(manifest.get("source_doc_type") or "other"),
        "artifact_mode": str(manifest.get("artifact_mode") or ""),
        "stage": str(status.get("stage") or "prepared"),
        "status": str(status.get("status") or "prepared"),
        "next_action": str(status.get("next_action") or "refresh"),
        "blocking_reasons": list(status.get("blocking_reasons") or []),
        "progress_percent": int(status.get("progress_percent") or 0),
        "review_ready": (status.get("coverage") or {}).get("review_ready"),
        "candidate_count": int(progress.get("candidate_count") or 0),
        "decided_count": int(progress.get("decided_count") or 0),
        "accepted_count": int(progress.get("accepted_count") or 0),
        "updated_at": str(status.get("updated_at") or manifest.get("created_at") or ""),
        "needs_attention": False,
    }


def _scan_runs(workbench_root: Path) -> list[dict[str, Any]]:
    root = workbench_root.resolve()
    if not root.exists():
        return []
    rows: list[dict[str, Any]] = []
    for candidate in sorted(root.iterdir(), key=lambda path: path.name):
        if not candidate.is_dir() or candidate.is_symlink():
            continue
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
            rows.append(_read_run(resolved))
        except (DocumentDistillationError, OSError, ValueError, json.JSONDecodeError) as exc:
            rows.append(
                {
                    "run_id": candidate.name,
                    "document_id": None,
                    "source_file_id": None,
                    "parse_strategy": "fast",
                    "source_title": candidate.name,
                    "source_authority": "unknown",
                    "source_doc_type": "other",
                    "artifact_mode": "",
                    "stage": "needs_attention",
                    "status": "needs_attention",
                    "next_action": "inspect_run",
                    "blocking_reasons": [getattr(exc, "code", exc.__class__.__name__)],
                    "progress_percent": 0,
                    "review_ready": False,
                    "candidate_count": 0,
                    "decided_count": 0,
                    "accepted_count": 0,
                    "updated_at": "",
                    "needs_attention": True,
                }
            )
    return rows


def _document_case_counts(conn: Any) -> dict[str, int]:
    rows = fetch_all(
        conn,
        """SELECT v.document_id,COUNT(*) AS n
           FROM document_distillation_remediation_cases c
           JOIN distilled_document_versions v ON v.version_id=c.version_id
           WHERE c.status NOT IN ('resolved','dismissed')
           GROUP BY v.document_id""",
    )
    return {str(row["document_id"]): int(row.get("n") or 0) for row in rows}


def list_workspace_documents(conn: Any, workbench_root: Path) -> dict[str, Any]:
    runs = _scan_runs(workbench_root)
    run_by_id = {str(row["run_id"]): row for row in runs}
    runs_by_document: dict[str, list[dict[str, Any]]] = {}
    for row in runs:
        if row.get("document_id"):
            runs_by_document.setdefault(str(row["document_id"]), []).append(row)

    documents = fetch_all(
        conn,
        """SELECT d.*,v.version_id AS current_version_id,v.version_number AS current_version_number,
                  v.run_id AS current_run_id,v.collection_id AS current_collection_id,
                  v.updated_at AS current_version_updated_at
           FROM distilled_documents d
           LEFT JOIN distilled_document_versions v
             ON v.document_id=d.document_id AND v.lifecycle_status='current'
           WHERE d.status='active'
           ORDER BY d.updated_at DESC,d.document_id""",
    )
    case_counts = _document_case_counts(conn)
    output: list[dict[str, Any]] = []
    bound_run_ids: set[str] = set()
    for document in documents:
        document_id = str(document["document_id"])
        candidate_runs = list(runs_by_document.get(document_id) or [])
        current_run_id = str(document.get("current_run_id") or "")
        if current_run_id and current_run_id in run_by_id:
            candidate_runs.append(run_by_id[current_run_id])
        deduped = {str(row["run_id"]): row for row in candidate_runs}
        latest = sorted(deduped.values(), key=lambda row: (str(row.get("updated_at") or ""), str(row["run_id"])), reverse=True)
        run = latest[0] if latest else None
        bound_run_ids.update(deduped)
        feedback_count = case_counts.get(document_id, 0)
        output.append(
            {
                "document_id": document_id,
                "title": document.get("title"),
                "source_authority": document.get("source_authority"),
                "current_version_id": document.get("current_version_id"),
                "current_version_number": document.get("current_version_number"),
                "current_run_id": current_run_id or None,
                "active_run": run,
                "current_task": _task_label(run or {}, feedback_count),
                "pending_review_count": max(int((run or {}).get("candidate_count") or 0) - int((run or {}).get("decided_count") or 0), 0),
                "open_feedback_count": feedback_count,
                "chat_status": "ready" if document.get("current_version_id") else "not_published",
                "updated_at": (run or {}).get("updated_at") or document.get("current_version_updated_at") or document.get("updated_at"),
            }
        )

    unregistered = [row for row in runs if str(row["run_id"]) not in bound_run_ids and not row.get("document_id")]
    return {"documents": output, "unregistered_runs": unregistered}


def list_document_remediation_cases(conn: Any, document_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """SELECT c.* FROM document_distillation_remediation_cases c
           JOIN distilled_document_versions v ON v.version_id=c.version_id
           WHERE v.document_id=%s
           ORDER BY c.created_at DESC,c.case_id""",
        (document_id,),
    )


def get_document_workspace(conn: Any, document_id: str, workbench_root: Path) -> dict[str, Any]:
    document = fetch_one(conn, "SELECT * FROM distilled_documents WHERE document_id=%s", (document_id,))
    if not document:
        raise ValueError("distilled_document_not_found")
    versions = list_versions(conn, document_id)
    runs = [row for row in _scan_runs(workbench_root) if row.get("document_id") == document_id]
    version_run_ids = {str(row.get("run_id") or "") for row in versions}
    known = {str(row["run_id"]): row for row in runs}
    for run_id in version_run_ids:
        if run_id and run_id not in known:
            run_dir = (workbench_root / run_id).resolve()
            try:
                run_dir.relative_to(workbench_root.resolve())
                if run_dir.is_dir() and not run_dir.is_symlink():
                    known[run_id] = _read_run(run_dir)
            except (OSError, ValueError, DocumentDistillationError, json.JSONDecodeError):
                continue
    ordered_runs = sorted(known.values(), key=lambda row: (str(row.get("updated_at") or ""), str(row["run_id"])), reverse=True)
    active_run = ordered_runs[0] if ordered_runs else None
    cases = list_document_remediation_cases(conn, document_id)
    current = next((row for row in versions if row.get("lifecycle_status") == "current"), None)
    return {
        "document": document,
        "current_version": current,
        "versions": versions,
        "runs": ordered_runs,
        "active_run": active_run,
        "remediation_cases": cases,
        "current_task": _task_label(active_run or {}, len([row for row in cases if row.get("status") not in {"resolved", "dismissed"}])),
    }
