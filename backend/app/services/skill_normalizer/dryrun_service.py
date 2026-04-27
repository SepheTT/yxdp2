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
    _resolve_review_approval_and_dept,
)
from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
from app.services.upload_service import register_copied_file

from .fixtures_registry import load_fixture
from .metrics import record_dryrun
from .pipeline import _load_draft_record, _materialize_reference_bindings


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
        SELECT skill_id, applicable_review_type, execution_profile, department_id
        FROM skills
        WHERE skill_id = %s
        """,
        (draft["skill_id"],),
    )
    if not skill:
        raise ValueError("draft_version_not_found")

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
    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version,
          owner_user_id, visibility_scope, department_id, approval_status, run_purpose, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json([review_type]),
            dumps_json([str(draft["skill_id"])]),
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
    asyncio.run(_enqueue_review_workflow_job(settings.redis_url, run_id))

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

    run = fetch_one(
        conn,
        """
        SELECT run_id, primary_skill_id, status, run_purpose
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
