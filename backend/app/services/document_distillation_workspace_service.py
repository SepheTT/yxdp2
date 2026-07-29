from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.document_distillation_lifecycle_service import (
    list_versions,
    resolve_current_source_run,
)
from app.services.document_distillation_pipeline import (
    ACTIVE_STAGES,
    DocumentDistillationError,
    human_decision_progress,
    load_manifest,
    redacted_status,
)


def _task_label(status: dict[str, Any], feedback_count: int) -> str:
    if feedback_count:
        return "处理反馈"
    action = str(status.get("next_action") or "")
    if status.get("run_kind") == "source_ingest" and action == "refresh":
        return "等待原文解析完成"
    return {
        "preflight": "开始预检",
        "confirm_scope": "确认整理范围",
        "start": "开始整理",
        "refresh": "等待整理完成",
        "review_content": "审核候选内容",
        "remediate_coverage": "处理覆盖阻断",
        "validate_pack": "校验蒸馏结果",
        "import_staging": "发布审核结果",
        "done": "查看当前版本",
        "retry": "处理运行失败",
        "legacy_coverage_unproven": "按当前流程重新整理",
        "ask_document": "问这份文档",
        "retry_source_index": "重新建立索引",
    }.get(action, "查看文档")


def _current_source_projection(
    run: dict[str, Any] | None,
    source_identity: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Keep legacy full-distillation state out of the source-first UI.

    A migrated document may use a legacy run as the owner of its successful
    parse.  The run remains available in ``runs`` for technical history, while
    its source projection reflects only whether that exact parse is searchable.
    """
    if (
        not run
        or not source_identity
        or run.get("run_kind") == "source_ingest"
        or str(run.get("run_id") or "")
        != str(source_identity.get("source_run_id") or "")
    ):
        return run
    ready = int(source_identity.get("source_chunk_count") or 0) > 0
    projected = dict(run)
    projected.update(
        {
            "run_kind": "source_ingest",
            "targeted_status": None,
            "source_file_id": source_identity.get("source_file_id")
            or run.get("source_file_id"),
            "stage": "source_ready" if ready else "source_index_failed",
            "status": "completed" if ready else "failed",
            "next_action": "ask_document" if ready else "retry_source_index",
            "blocking_reasons": [] if ready else ["source_index_failed"],
            "progress_percent": 100 if ready else 0,
            "completed_units": int(source_identity.get("source_chunk_count") or 0),
            "total_units": int(source_identity.get("source_chunk_count") or 0),
            "candidate_count": 0,
            "decided_count": 0,
            "accepted_count": 0,
            "review_ready": None,
        }
    )
    return projected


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
        # Carried so callers can detect a manifest that has drifted away from
        # the document row it claims to belong to.
        "logical_source_key": str(governance.get("logical_source_key") or "") or None,
        "source_file_id": str(manifest.get("source_file_id") or "") or None,
        "parse_strategy": str(manifest.get("parse_strategy") or "fast"),
        "source_title": str(manifest.get("source_title") or run_dir.name),
        "source_authority": str(manifest.get("source_authority") or "unknown"),
        "source_doc_type": str(manifest.get("source_doc_type") or "other"),
        "artifact_mode": str(manifest.get("artifact_mode") or ""),
        "run_kind": str(manifest.get("run_kind") or "legacy_full"),
        "targeted_status": str(manifest.get("targeted_status") or "") or None,
        "source_run_id": str(manifest.get("source_run_id") or "") or None,
        "source_parse_run_id": str(
            manifest.get("source_parse_run_id") or manifest.get("parse_run_id") or ""
        )
        or None,
        "source_document_ir_hash": str(
            manifest.get("source_document_ir_hash")
            or manifest.get("document_ir_hash")
            or ""
        )
        or None,
        "objective_text": str(manifest.get("objective_text") or ""),
        # The current version this target was created against, i.e. its own
        # publish baseline and parent version. Projected so a caller publishes
        # the baseline the target was built on instead of whatever the page
        # happens to show as current now.
        "expected_current_version_id": str(
            manifest.get("expected_current_version_id") or ""
        )
        or None,
        "stage": str(status.get("stage") or "prepared"),
        "status": str(status.get("status") or "prepared"),
        "next_action": str(status.get("next_action") or "refresh"),
        "blocking_reasons": list(status.get("blocking_reasons") or []),
        "progress_percent": int(status.get("progress_percent") or 0),
        "completed_units": int(status.get("completed_units") or 0),
        "total_units": int(status.get("total_units") or 0),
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
        source: dict[str, Any] | None = next(
            (
                row
                for row in latest
                if row.get("run_kind") == "source_ingest"
            ),
            None,
        )
        source_identity: dict[str, Any] | None = None
        try:
            source_identity = resolve_current_source_run(conn, document_id)
            if source is None:
                source = run_by_id.get(str(source_identity["source_run_id"]))
            source = _current_source_projection(source, source_identity)
        except ValueError:
            source_identity = None
        derivations = [
            row for row in latest if row.get("run_kind") == "targeted_derivation"
        ]
        non_terminal = [
            row
            for row in derivations
            if row.get("targeted_status")
            in {"prepared", "running", "review_pending", "partially_failed", "source_stale"}
            and str(row.get("run_id") or "") != current_run_id
        ]
        derivation = non_terminal[0] if non_terminal else (derivations[0] if derivations else None)
        current_derivation = bool(
            derivation
            and document.get("current_version_id")
            and str(derivation.get("run_id") or "") == current_run_id
        )
        run = derivation or source or (latest[0] if latest else None)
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
                "source_run": source,
                "current_source": source_identity,
                "derivation_run": derivation,
                "current_task": (
                    _task_label(run or {}, feedback_count)
                    if not current_derivation or feedback_count
                    else "查看当前版本"
                ),
                "pending_review_count": (
                    0
                    if current_derivation
                    else max(
                        int((run or {}).get("candidate_count") or 0)
                        - int((run or {}).get("decided_count") or 0),
                        0,
                    )
                ),
                "open_feedback_count": feedback_count,
                "chat_status": (
                    "ready" if _source_is_answerable(source_identity) else "source_index_failed"
                ),
                "source_status": (
                    "processing"
                    if source
                    and source.get("stage") in {"prepared", "queued", "parsing"}
                    else "ready"
                    if _source_is_answerable(source_identity)
                    else "failed"
                ),
                "derivation_status": (
                    "published"
                    if current_derivation
                    else derivation.get("targeted_status")
                    if derivation
                    else "published"
                    if document.get("current_version_id")
                    else "not_created"
                ),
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
    try:
        current_source = resolve_current_source_run(conn, document_id)
    except ValueError:
        current_source = None
    source_run = next(
        (
            row
            for row in ordered_runs
            if row.get("run_kind") == "source_ingest"
        ),
        None,
    )
    if source_run is None:
        source_run = next(
            (
                row
                for row in ordered_runs
                if current_source
                and row.get("run_id") == current_source.get("source_run_id")
            ),
            None,
        )
    if source_run is None:
        source_run = next(
            (
                row
                for row in ordered_runs
                if row.get("run_kind") != "targeted_derivation"
            ),
            None,
        )
    source_run = _current_source_projection(source_run, current_source)
    derivations = [
        row for row in ordered_runs if row.get("run_kind") == "targeted_derivation"
    ]
    current = next(
        (row for row in versions if row.get("lifecycle_status") == "current"),
        None,
    )
    current_run_id = str((current or {}).get("run_id") or "")
    active_derivations = [
        row
        for row in derivations
        if row.get("targeted_status")
        in {"prepared", "running", "review_pending", "partially_failed", "source_stale"}
        and str(row.get("run_id") or "") != current_run_id
    ]
    derivation_run = (
        active_derivations[0]
        if active_derivations
        else derivations[0]
        if derivations
        else None
    )
    if (
        derivation_run
        and current_run_id
        and str(derivation_run.get("run_id") or "") == current_run_id
    ):
        derivation_run = {
            **derivation_run,
            "targeted_status": "published",
            "stage": "completed",
            "status": "completed",
            "next_action": "done",
        }
    active_run = derivation_run or source_run
    cases = list_document_remediation_cases(conn, document_id)
    return {
        "document": document,
        "current_version": current,
        "versions": versions,
        "runs": ordered_runs,
        "active_run": active_run,
        "source_run": source_run,
        "current_source": current_source,
        "derivation_run": derivation_run,
        "chat_status": (
            "ready" if _source_is_answerable(current_source) else "source_index_failed"
        ),
        "source_status": (
            "processing"
            if source_run
            and source_run.get("stage") in {"prepared", "queued", "parsing"}
            else "ready"
            if _source_is_answerable(current_source)
            else "failed"
        ),
        "remediation_cases": cases,
        "current_task": _task_label(active_run or {}, len([row for row in cases if row.get("status") not in {"resolved", "dismissed"}])),
    }


def _source_is_answerable(source_identity: dict[str, Any] | None) -> bool:
    """Can 问文档 read this document's source text right now?

    Two eras have to answer this correctly during the migration window:

    * a document that has been rebuilt answers from the canonical KB projection
      of its *active* parse run — it has no `document_source` chunks at all, so
      counting those would report a converged document as broken;
    * a document that has not been rebuilt still answers from its legacy
      `document_source` chunks.
    """
    identity = source_identity or {}
    if identity.get("canonical_source_ready"):
        return True
    return int(identity.get("source_chunk_count") or 0) > 0


# ─── 资料库文件 → 文档知识 relationship ──────────────────────────────
#
# Exact bindings and content-identity candidates are deliberately kept apart.
# Only an exact binding proves that *this* file_id belongs to a document; a
# matching content hash merely proves some document was registered under the
# same owner/authority/logical key.


def _exact_document_bindings(
    conn: Any, workbench_root: Path, file_id: str
) -> dict[str, dict[str, Any]]:
    """Document ids that this exact ``file_id`` is bound to, with their evidence.

    Two sources count, and both are needed: a parse row only appears once the
    document has actually been parsed, so the run manifest is the *only*
    evidence during the initial-intake and queued-new-version window.

    ``targeted_derivation`` runs are excluded because they are derivation work
    over an already-established source, not a source binding. Manifests written
    before ``run_kind`` existed carry no key at all and are read back as
    ``legacy_full``; those are real source bindings and must be honoured.
    """
    bindings: dict[str, dict[str, Any]] = {}
    for row in fetch_all(
        conn,
        "SELECT DISTINCT document_id FROM document_parse_runs WHERE source_file_id=%s",
        (file_id,),
    ):
        document_id = str(row.get("document_id") or "")
        if document_id:
            bindings.setdefault(document_id, {"document_id": document_id, "run": None})

    for run in _scan_runs(workbench_root):
        if str(run.get("source_file_id") or "") != str(file_id):
            continue
        if run.get("run_kind") == "targeted_derivation":
            continue
        document_id = str(run.get("document_id") or "")
        if not document_id:
            continue
        bindings.setdefault(document_id, {"document_id": document_id, "run": None})
        bindings[document_id]["run"] = run
    return bindings


def _identity_candidates(
    conn: Any, file_id: str, owner_user_id: str
) -> list[dict[str, Any]]:
    """Documents sharing this file's content identity, across every authority.

    Authority is deliberately *not* filtered in SQL: the caller needs to see a
    rival authority holding the same content in order to refuse recovery.
    """
    file_row = fetch_one(
        conn, "SELECT file_sha256 FROM files WHERE file_id=%s", (file_id,)
    )
    logical_source_key = f"source-file:{(file_row or {}).get('file_sha256') or file_id}"
    return list(
        fetch_all(
            conn,
            """SELECT * FROM distilled_documents
               WHERE owner_user_id=%s AND logical_source_key=%s AND status='active'""",
            (owner_user_id, logical_source_key),
        )
    )


def _document_has_exact_binding(
    conn: Any, workbench_root: Path, document_id: str
) -> bool:
    """Whether any file is already exactly bound to this document."""
    if fetch_all(
        conn,
        "SELECT parse_run_id FROM document_parse_runs WHERE document_id=%s LIMIT 1",
        (document_id,),
    ):
        return True
    return any(
        str(run.get("document_id") or "") == str(document_id)
        and run.get("run_kind") != "targeted_derivation"
        and str(run.get("source_file_id") or "")
        for run in _scan_runs(workbench_root)
    )


def resolve_document_knowledge_for_file(
    conn: Any,
    workbench_root: Path,
    *,
    file_id: str,
    owner_user_id: str,
    source_authority: str | None = None,
) -> dict[str, Any]:
    exact = _exact_document_bindings(conn, workbench_root, file_id)
    candidates = _identity_candidates(conn, file_id, owner_user_id)
    result = {
        "relationship_status": "unlinked",
        "document_id": None,
        "run_id": None,
        "run_state": None,
        "exact_document_count": len(exact),
        "hash_candidate_count": len(candidates),
    }
    if not exact:
        if not candidates:
            return result
        # Only a content-hash lead from here on. Anything that cannot be proven
        # to be *this* file's document fails closed rather than guessing.
        if not source_authority:
            return {**result, "relationship_status": "identity_unproven"}
        matching = [
            row
            for row in candidates
            if str(row.get("source_authority") or "") == str(source_authority)
        ]
        if len(matching) != 1 or len(candidates) != 1:
            return {**result, "relationship_status": "identity_unproven"}
        candidate_id = str(matching[0]["document_id"])
        if _document_has_exact_binding(conn, workbench_root, candidate_id):
            return {**result, "relationship_status": "identity_unproven"}
        return {
            **result,
            "relationship_status": "identity_only_orphan",
            "document_id": candidate_id,
        }

    owned: list[dict[str, Any]] = []
    for document_id, binding in exact.items():
        document = fetch_one(
            conn,
            "SELECT * FROM distilled_documents WHERE document_id=%s",
            (document_id,),
        )
        if (
            not document
            or document.get("status") != "active"
            or str(document.get("owner_user_id") or "") != str(owner_user_id)
        ):
            # Binding drift or a cross-owner document: never pick one of them.
            return {**result, "relationship_status": "ambiguous"}

        # The manifest and the document row must still describe the same source.
        # A manifest claiming a different authority or logical key than the
        # document it points at means the two records have diverged; acting on it
        # would let a drifted manifest re-point an existing document's source.
        run = binding.get("run") or {}
        for manifest_value, document_value in (
            (run.get("source_authority"), document.get("source_authority")),
            (run.get("logical_source_key"), document.get("logical_source_key")),
        ):
            if manifest_value and str(manifest_value) != str(document_value or ""):
                return {
                    **result,
                    "relationship_status": "ambiguous",
                    "run_state": "binding_drift",
                }
        owned.append(binding)
    if len(owned) > 1:
        return {**result, "relationship_status": "ambiguous"}

    document_id = str(owned[0]["document_id"])
    try:
        source = resolve_current_source_run(conn, document_id)
    except ValueError:
        source = None
    if source and int(source.get("source_chunk_count") or 0) > 0:
        return {**result, "relationship_status": "ready", "document_id": document_id}

    run = owned[0].get("run") or {}
    run_id = str(run.get("run_id") or "")
    if not run_id:
        # Bound by a parse row alone, and that parse is not usable. The document
        # exists and belongs to this file; recovery must rebuild its source
        # rather than send the user back to "建立文档知识".
        return {
            **result,
            "relationship_status": "recoverable_run",
            "document_id": document_id,
            "run_id": None,
            "run_state": "no_run_artifact",
        }
    try:
        state = redacted_status(workbench_root / run_id)
    except (DocumentDistillationError, OSError, ValueError, json.JSONDecodeError):
        state = {}
    stage = str(state.get("stage") or run.get("stage") or "")
    job_id = str(state.get("job_id") or "")
    if stage in ACTIVE_STAGES:
        # A persisted queued/running stage records intent, not liveness. Only
        # ARQ can prove the job exists, and this read-only path deliberately
        # does not touch Redis, so recovery must stay on the table.
        run_state = "needs_verification"
    elif stage == "prepared":
        run_state = "prepared_no_job" if not job_id else "needs_verification"
    elif stage == "orphaned_job":
        run_state = "orphaned_job"
    elif stage == "failed" and state.get("retryable"):
        run_state = "retryable_failed"
    else:
        # Blocked or non-retryable: still an established document owned by this
        # file. The user must be sent to the document to read why it failed —
        # never back to "建立文档知识", which would re-create it.
        run_state = "terminal_not_recoverable"
    return {
        **result,
        "relationship_status": "recoverable_run",
        "document_id": document_id,
        "run_id": run_id,
        "run_state": run_state,
    }
