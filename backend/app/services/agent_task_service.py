"""In-process entry: one hospital case (院内病案号) → one skill background run.

Resolves ``hospital_case_id`` via ``encounter_identifiers.medical_record_no``,
picks the default readable version, then launches through the existing
``create_general_task`` / encounter-binding path. Does not touch the Chat
adapter or pi_v1 Default Agent ingress.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from app.core.database import fetch_all, fetch_one, get_conn
from app.services.general_task_service import create_general_task, get_general_task
from app.services.patient_record_identity import normalize as normalize_identifier
from app.services.patient_record_run_context import load_user
from app.services.patient_record_skill_input import schema_fields
from app.services import patient_record_access as access
from app.services import patient_record_versions as versions
from app.services.skill_runtime_policy import resolve_runtime_policy

logger = logging.getLogger(__name__)

_RUNNING = frozenset({"queued", "running"})


class AgentTaskError(ValueError):
    """Launch refusal carrying the mainline's plain-language message, if any.

    ``str(exc)`` stays the stable code so callers that map codes keep working.
    """

    def __init__(self, code: str, message: str | None = None):
        super().__init__(code)
        self.code = code
        self.message = message

_TERMINAL = frozenset({"success", "failed", "cancelled"})


def submit_agent_task(
    *,
    user_id: str,
    skill_id: str,
    hospital_case_id: str | None,
    user_role: str = "member",
    skill_version_id: str | None = None,
    content: str | None = None,
    medcase_id: str | None = None,
    token_cap: int | None = None,
) -> dict[str, str]:
    """Launch one skill run for one 院内病案号.

    ``token_cap`` (batch items) bounds the run and its child calls to that many
    input+output tokens through the mainline frozen run limits.

    Returns ``{run_id, encounter_id, version_id, hospital_case_id}`` immediately
    (run is queued for workers). ``content`` is optional extra ``input_text``.
    """

    skill_id = str(skill_id or "").strip()
    if not skill_id:
        raise ValueError("agent_task_skill_id_required")
    hospital_case_id = str(hospital_case_id or "").strip()
    if not hospital_case_id and medcase_id is None:
        raise ValueError("agent_task_hospital_case_required")

    is_admin = str(user_role or "").strip().lower() == "admin"
    with get_conn() as conn:
        try:
            user = load_user(conn, user_id)
        except HTTPException as exc:
            raise ValueError("agent_task_user_unavailable") from exc

        if medcase_id is None:
            resolved = _resolve_hospital_case(conn, hospital_case_id=hospital_case_id, user=user)
        else:
            from app.services.medcase_read_state import require_case_version
            try:
                resolved = {**require_case_version(conn, user, medcase_id), "hospital_case_id": hospital_case_id}
            except HTTPException as exc:
                raise ValueError("agent_task_medcase_not_ready") from exc
        version = _load_runnable_version(
            conn,
            skill_id=skill_id,
            skill_version_id=skill_version_id,
            user_id=user_id,
            is_admin=is_admin,
        )
        encounter_key = _encounter_field_key(version)
        from app.services.skill_run_draft import LIVE_OPTION

        payload: dict[str, Any] = {
            "skill_id": skill_id,
            # Hospital launch: opts this run into the live draft and report replay.
            "options": {LIVE_OPTION: True},
            "general_input": {
                encounter_key: {
                    "encounter_id": resolved["encounter_id"],
                    "version_id": resolved["version_id"],
                }
            },
        }
        if content and str(content).strip():
            payload["input_text"] = str(content).strip()
        if token_cap is not None:
            from app.services.runtime_limits import RUN_TOKEN_CAP_OPTION
            payload["options"][RUN_TOKEN_CAP_OPTION] = int(token_cap)

        try:
            created = create_general_task(
                conn,
                payload,
                user_id=user_id,
                is_admin=is_admin,
                skill_version_id=str(version["skill_version_id"]),
                refresh_patient_record_source=medcase_id is None,
            )
        except HTTPException as exc:
            detail = exc.detail
            if isinstance(detail, dict):
                # Mainline record gates answer {code, message}; keep the message
                # for the batch detail instead of the raw dict text.
                raise AgentTaskError(str(detail.get("code") or "agent_task_launch_failed"),
                                     str(detail.get("message") or "").strip() or None) from exc
            raise AgentTaskError(str(detail or "agent_task_launch_failed")) from exc
        except ValueError:
            raise

    return {
        "run_id": str(created["run_id"]),
        "encounter_id": resolved["encounter_id"],
        "version_id": resolved["version_id"],
        "hospital_case_id": resolved["hospital_case_id"],
    }


def get_agent_task_result(*, run_id: str, reader_user_id: str | None = None) -> dict[str, Any]:
    """Return ``status`` running/success/failed/cancelled plus output when done."""

    run_id = str(run_id or "").strip()
    if not run_id:
        raise ValueError("agent_task_run_id_required")
    with get_conn() as conn:
        # The reader is the batch owner: mainline read-back checks apply to them.
        task = get_general_task(conn, run_id, reader_user_id=reader_user_id)
        if task is None:
            raise ValueError("agent_task_not_found")
        status = str(task.get("status") or "")
        if status in _RUNNING:
            mapped = "running"
        elif status in _TERMINAL:
            mapped = status
        else:
            mapped = "failed"
        return {
            "status": mapped,
            "run_id": run_id,
            "final_text": (str(task.get("output") or "").strip() or None) if mapped != "running" else None,
            "output_object": task.get("output_object") if mapped != "running" else None,
            "error_code": task.get("error") if mapped in {"failed", "cancelled"} else None,
            "skill_id": task.get("skill_id"),
        }


def _resolve_hospital_case(conn, *, hospital_case_id: str, user) -> dict[str, str]:
    """Map 院内病案号 → one readable encounter/version, or fail closed."""

    normalized = normalize_identifier("medical_record_no", hospital_case_id)
    rows = fetch_all(
        conn,
        """SELECT DISTINCT encounter_id FROM encounter_identifiers
            WHERE identifier_type='medical_record_no' AND normalized_value=%s""",
        (normalized,),
    )
    roots: list[str] = []
    seen: set[str] = set()
    hidden = 0
    for row in rows:
        try:
            root = versions.resolve(conn, str(row["encounter_id"]))
        except ValueError:
            continue
        if root in seen:
            continue
        try:
            access.encounter(conn, root, user)
        except HTTPException:
            # The identifier row points at a real record the caller cannot read.
            # Keep that separate from "this 病案号 was never imported" so the
            # operator is not told to re-import a record that already exists.
            if fetch_one(conn, "SELECT 1 AS one FROM encounters WHERE encounter_id=%s", (root,)):
                hidden += 1
            continue
        seen.add(root)
        roots.append(root)

    if not roots:
        if hidden:
            raise ValueError("agent_task_hospital_case_not_visible")
        raise ValueError("agent_task_hospital_case_not_found")
    if len(roots) > 1:
        # 同一病案号对应多份未合并的病历：按导入时间取最新的一份（口径已定）。
        # 其余病历不会被本次任务检查，也不在这里提示——批量任务一条病案号只跑一次。
        meta = {
            row["encounter_id"]: row
            for row in fetch_all(
                conn,
                "SELECT encounter_id, created_at FROM encounters WHERE encounter_id=ANY(%s)",
                (roots,),
            )
        }
        encounter_id = max(roots, key=lambda eid: meta.get(eid, {}).get("created_at") or "")
    else:
        encounter_id = roots[0]
    encounter = access.encounter(conn, encounter_id, user)
    selected = versions.selection(
        versions.versions(conn, encounter_id, encounter["uploaded_by"])
    )
    version_id = selected.get("default_readable_version_id")
    if not version_id:
        raise ValueError("agent_task_hospital_case_not_readable")
    return {
        "encounter_id": encounter_id,
        "version_id": str(version_id),
        "hospital_case_id": normalized,
    }


def _load_runnable_version(
    conn,
    *,
    skill_id: str,
    skill_version_id: str | None,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    pinned = str(skill_version_id or "").strip() or None
    decision = resolve_runtime_policy(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=is_admin,
        purpose="production_review",
        explicit_version_id=pinned,
        require_published_version=True,
    )
    version_id = str(decision.get("version_id") or "").strip()
    if not decision.get("can_run") or not version_id:
        raise ValueError(str(decision.get("reason") or "agent_task_skill_not_runnable"))
    if pinned and version_id != pinned:
        raise ValueError("agent_task_skill_version_mismatch")
    row = fetch_one(
        conn,
        """SELECT * FROM skill_versions
            WHERE skill_id=%s AND skill_version_id=%s""",
        (skill_id, version_id),
    )
    if row is None:
        raise ValueError("agent_task_skill_not_runnable")
    return row


def _encounter_field_key(version: dict[str, Any]) -> str:
    keys = [str(f["key"]) for f in schema_fields(version) if f.get("type") == "encounter"]
    if len(keys) != 1:
        raise ValueError("agent_task_skill_not_encounter")
    return keys[0]
