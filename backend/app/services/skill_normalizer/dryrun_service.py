from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.schemas.reviews import CreateReviewRequest, PatientContext, RuntimeOptions
from app.services.library_access_service import resolve_readable_doc_ids
from app.services.review_service import (
    _enqueue_review_workflow_job,
    _ensure_review_case,
    _log_review_enqueue_failure,
    _resolve_review_approval_and_dept,
)
from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
from app.services.upload_service import register_copied_file

from .fixtures_registry import load_fixture
from .metrics import record_dryrun
from .pipeline import (
    _NL_AUTHORING_SOURCE,
    _load_draft_record,
    _materialize_reference_bindings,
    _nl_authoring_supports_review_type,
)


@dataclass
class NormalizeDryRunResult:
    run_id: str
    run_purpose: str
    status: str
    findings_count: int


@dataclass
class NormalizeDryRunApproveResult:
    draft_id: str
    run_id: str
    approved_at: str


def _load_draft_for_dryrun(conn, draft_version_id: str) -> dict:
    try:
        draft = _load_draft_record(conn, draft_version_id)
    except ValueError as exc:
        if str(exc) == "draft_not_found":
            raise ValueError("draft_version_not_found") from exc
        raise
    if bool(draft.get("is_published")):
        raise ValueError("draft_version_already_published")
    # The /skill-normalize/dryrun endpoint sets run_purpose='authoring_dryrun',
    # which forces V2 in the worker. Without this provenance check, any
    # unpublished skill_version (manual import, legacy draft, etc.) could
    # ride the NL authoring V2 override path. Approve_dryrun would then bless
    # the resulting qc_run.succeeded row and the draft could ship.
    authoring_source = str(draft.get("authoring_source") or "").strip()
    if authoring_source != _NL_AUTHORING_SOURCE:
        raise ValueError("draft_not_nl_authored")
    return draft


def _assert_draft_access(draft: dict, *, current_user_id: str, is_admin: bool) -> None:
    owner = draft.get("owner_user_id") or draft.get("updated_by")
    if not is_admin and owner and owner != current_user_id:
        raise ValueError("not_authorized_for_draft")


def _materialize_fixture_text_file(*, fixture_id: str, patient_record_text: str) -> Path:
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        suffix=f"_{fixture_id}.txt",
        delete=False,
        encoding="utf-8",
    )
    try:
        handle.write(patient_record_text)
        handle.flush()
        return Path(handle.name)
    finally:
        handle.close()


def run_dryrun(
    conn,
    *,
    draft_version_id: str,
    fixture_id: str,
    current_user_id: str,
    is_admin: bool,
) -> NormalizeDryRunResult:
    draft = _load_draft_for_dryrun(conn, draft_version_id)
    _assert_draft_access(draft, current_user_id=current_user_id, is_admin=is_admin)

    skill = fetch_one(
        conn,
        """
        SELECT skill_id, applicable_review_type, execution_profile, department_id,
               capability_type
        FROM skills
        WHERE skill_id = %s
        """,
        (draft["skill_id"],),
    )
    if not skill:
        raise ValueError("draft_version_not_found")

    # Defense in depth: NL preview already refuses to persist drafts for
    # unsupported review_types, but legacy rows / direct INSERTs could still
    # arrive here. Without a section_schema preset, build_document_sections
    # silently no-ops and run_reasoning_units sees an empty role_map; the
    # dryrun would come back as success/insufficient_info and approve_dryrun
    # would have nothing real to bless. authoring_dryrun also force-enables
    # V2 in the worker, so we must fail closed for blank review_type too —
    # otherwise we'd dispatch a run with review_types_json=[""].
    review_type = str(skill.get("applicable_review_type") or "").strip()
    if not _nl_authoring_supports_review_type(review_type):
        raise ValueError("applicable_review_type_not_supported_by_nl_authoring")

    fixture = load_fixture(fixture_id)
    source_doc_ids = loads_json(draft.get("source_doc_ids_json"), [])
    if source_doc_ids:
        _materialize_reference_bindings(
            conn,
            skill_id=str(draft["skill_id"]),
            doc_ids=list(source_doc_ids),
        )

    temp_path = _materialize_fixture_text_file(
        fixture_id=fixture.fixture_id,
        patient_record_text=fixture.patient_record_text,
    )
    try:
        file_record = register_copied_file(
            conn,
            source_path=temp_path,
            original_name=f"{fixture.fixture_id}.txt",
            user_id=current_user_id,
            owner_user_id=current_user_id,
            visibility_scope="user",
            source_channel="nl_authoring_dryrun_fixture",
        )
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass

    review_type = str(skill.get("applicable_review_type") or "").strip()
    runtime_options = RuntimeOptions().model_dump()
    runtime_options["selected_skill_ids"] = [str(draft["skill_id"])]
    runtime_options["_user_id"] = current_user_id
    runtime_options["_accessible_kb_doc_ids"] = resolve_readable_doc_ids(
        conn,
        user_id=current_user_id,
        is_admin=is_admin,
    )
    runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)
    runtime_options["draft_version_id"] = draft_version_id
    runtime_options["fixture_id"] = fixture.fixture_id

    now = utc_now_iso()
    approval_status, department_id = _resolve_review_approval_and_dept(
        conn,
        [str(draft["skill_id"])],
        current_user_id,
    )
    review_payload = CreateReviewRequest(
        case_name=f"NL Dryrun {fixture.title}",
        patient_id_masked=f"FIXTURE-{fixture.fixture_id}",
        file_ids=[str(file_record["file_id"])],
        source_type="other",
        review_types=[review_type],
        skill_ids=[str(draft["skill_id"])],
        patient_context=PatientContext(
            manual_notes=f"fixture_id={fixture.fixture_id}; scenario={fixture.scenario_kind}"
        ),
        runtime_options=RuntimeOptions(),
    )
    case_id, case_version = _ensure_review_case(
        conn,
        review_payload,
        now=now,
        user_id=current_user_id,
        department_id=department_id,
    )

    run_id = str(uuid.uuid4())
    # selected_skills snapshot pins the DRAFT version_id (not latest published)
    # so the worker's _load_skill_version_for_dispatch loads the draft's
    # skill_config_json — which is what dispatch.py reads pipeline_plan from.
    # Without this list, worker._build_workflow_state returns selected_skills=[]
    # and the case_skill_run / V2-dispatch loop is skipped entirely.
    selected_skill_snapshots = [
        {
            "skill_id": str(draft["skill_id"]),
            "skill_version_id": draft_version_id,
            "version_label": str(draft.get("version_label") or ""),
            "capability_type": str(skill.get("capability_type") or "legacy_case_review"),
            "review_type": review_type,
            "sequence_no": 0,
            "attempt_no": 1,
        }
    ]
    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version,
          owner_user_id, visibility_scope, department_id, approval_status, run_purpose, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json([review_type]),
            dumps_json([str(draft["skill_id"])]),
            dumps_json(selected_skill_snapshots),
            "case",
            str(draft["skill_id"]),
            "queued",
            "normal",
            dumps_json(runtime_options),
            str(skill.get("execution_profile") or "medical_strict"),
            case_version,
            current_user_id,
            "user",
            department_id or skill.get("department_id"),
            approval_status,
            "authoring_dryrun",
            now,
        ),
    )

    # Commit review_run (status='queued') BEFORE enqueueing the arq job so the
    # worker can find the row when it picks up the job. Enqueue is async, so we
    # bridge from this sync caller via asyncio.run().
    conn.commit()
    settings = get_settings()
    try:
        asyncio.run(_enqueue_review_workflow_job(settings.redis_url, run_id))
    except Exception as exc:
        # Enqueue failed (e.g. Redis down). Mark the queued row as failed so the
        # frontend poller terminates instead of waiting forever, then re-raise so
        # the caller surfaces the error.
        _log_review_enqueue_failure(run_id, exc, only_if_status="queued")
        record_dryrun(
            conn,
            skill_version_id=draft_version_id,
            run_id=run_id,
            fixture_id=fixture.fixture_id,
            status="failed",
            success=False,
            findings_count=0,
        )
        raise

    record_dryrun(
        conn,
        skill_version_id=draft_version_id,
        run_id=run_id,
        fixture_id=fixture.fixture_id,
        status="queued",
        success=False,
        findings_count=0,
    )
    return NormalizeDryRunResult(
        run_id=run_id,
        run_purpose="authoring_dryrun",
        status="queued",
        findings_count=0,
    )


def approve_dryrun(
    conn,
    *,
    draft_version_id: str,
    run_id: str,
    current_user_id: str,
    is_admin: bool,
) -> NormalizeDryRunApproveResult:
    draft = _load_draft_for_dryrun(conn, draft_version_id)
    _assert_draft_access(draft, current_user_id=current_user_id, is_admin=is_admin)

    # selected_skills_json pins the exact draft skill_version_id this run
    # exercised. Without it a cross-draft success row could approve our draft.
    # final_outcome guards against approving a system-fallback / blocked /
    # insufficient_info run that still came back as status='success'.
    run = fetch_one(
        conn,
        """
        SELECT run_id, primary_skill_id, status, run_purpose, final_outcome,
               selected_skills_json
        FROM review_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not run:
        raise ValueError("dryrun_run_not_found")
    if str(run.get("primary_skill_id") or "") != str(draft.get("skill_id") or ""):
        raise ValueError("dryrun_run_mismatch")
    if str(run.get("run_purpose") or "") != "authoring_dryrun":
        raise ValueError("dryrun_run_purpose_invalid")
    if str(run.get("status") or "") != "success":
        raise ValueError("dryrun_run_not_completed")

    selected = loads_json(run.get("selected_skills_json"), [])
    if not isinstance(selected, list) or not any(
        str((entry or {}).get("skill_version_id") or "") == str(draft_version_id)
        for entry in selected
    ):
        raise ValueError("dryrun_run_version_mismatch")

    final_outcome = str(run.get("final_outcome") or "").strip().lower()
    if final_outcome in {"blocked", "insufficient_info"}:
        raise ValueError("dryrun_run_outcome_not_approvable")

    # An active V2-declarative qc_run row must exist and have succeeded —
    # otherwise we'd be approving a V1-fallback success or a still-running /
    # failed declarative attempt that just happened to leave review_runs.status
    # at 'success' from a prior path.
    qc_row = fetch_one(
        conn,
        """
        SELECT status, execution_path
        FROM qc_run
        WHERE review_run_id = %s
          AND skill_id = %s
          AND is_active = TRUE
        ORDER BY attempt_no DESC, sequence_no DESC
        LIMIT 1
        """,
        (run_id, str(draft.get("skill_id") or "")),
    )
    if not qc_row:
        raise ValueError("dryrun_run_qc_row_missing")
    if str(qc_row.get("execution_path") or "").strip() != "v2_declarative":
        raise ValueError("dryrun_run_not_v2_declarative")
    if str(qc_row.get("status") or "").strip() != "succeeded":
        raise ValueError("dryrun_run_qc_not_succeeded")

    # Reject runs whose only finding is the system fallback row written by
    # generate_report when no authored findings landed. trigger_conditions_json
    # carries rule_id='system_fallback' for that path.
    fallback_only = fetch_one(
        conn,
        """
        SELECT
          COUNT(*) AS total_findings,
          COUNT(*) FILTER (
            WHERE trigger_conditions_json::jsonb -> 'rule_id' = '"system_fallback"'
               OR trigger_conditions_json::jsonb -> 'rule_type' = '"system"'
          ) AS fallback_findings
        FROM findings
        WHERE run_id = %s
        """,
        (run_id,),
    ) or {}
    total = int(fallback_only.get("total_findings") or 0)
    fallback_count = int(fallback_only.get("fallback_findings") or 0)
    if total > 0 and fallback_count == total:
        raise ValueError("dryrun_run_fallback_only")

    approved_at = utc_now_iso()
    execute(
        conn,
        """
        UPDATE skill_versions
        SET last_dryrun_run_id = %s,
            dryrun_approved_at = %s
        WHERE skill_version_id = %s
        """,
        (run_id, approved_at, draft_version_id),
    )
    return NormalizeDryRunApproveResult(
        draft_id=draft_version_id,
        run_id=run_id,
        approved_at=approved_at,
    )


__all__ = [
    "NormalizeDryRunApproveResult",
    "NormalizeDryRunResult",
    "approve_dryrun",
    "run_dryrun",
]
