"""Resolve a user's usable HIS version by the exact imported case."""
import time
from typing import Literal

from fastapi import HTTPException

from app.core.database import fetch_all
from app.services import medcase_auto_read_service, patient_record_versions


NOT_READY = "请先读入病案，待整理完成后再试"
ReadStatusFilter = Literal["read", "unread", "active", "needs_manual", "failed"]
ACTIVE_STATUSES = frozenset((*medcase_auto_read_service.ACTIVE_READ_STATES,
                            *medcase_auto_read_service.ACTIVE_SOURCE_STATES, "waiting_processing"))


def matches_filter(state, read_status: ReadStatusFilter):
    if read_status == "read":
        return bool(state["version_id"])
    if read_status == "unread":
        return not state["version_id"]
    if read_status == "active":
        return state["status"] in ACTIVE_STATUSES
    if read_status == "failed":
        return state["status"] in {"failed", "import_failed"}
    return state["status"] == read_status


def version_ready(conn, version):
    if version["status"] != "active" or not version["encounter_id"]:
        return False
    view = patient_record_versions.list_processing_view(conn, version)
    return bool(view["recognition"].get("is_readable") and view["classification"]["run_ready"])


def read_states(conn, user_id, case_ids, *, include_detail_count=True):
    if not case_ids:
        return {}
    count = "(SELECT count(*) FROM mda_medcase_data d WHERE d.mcid=i.id)" if include_detail_count else "0"
    sources = fetch_all(conn, f"""SELECT i.id, {count} AS detail_count
        FROM mda_medcase_info i WHERE i.id=ANY(%s)""", (list(case_ids),))
    states = {row["id"]: {
        "detail_count": row["detail_count"], "version_id": None, "encounter_id": None,
        "has_version": False, "status": "unread", "using_previous": False, "job": None, "last_read_at": None,
    } for row in sources}
    now = time.time()
    versions = fetch_all(conn, """SELECT v.*, f.stored_path, f.storage_key, f.storage_backend,
        i.id AS medcase_id, op.status AS read_status, op.operation_id, p.parse_status,
        COALESCE(op.started_at, v.source_metadata_json->'source'->>'source_read_started_at', v.created_at)
            AS read_started_at,
        COALESCE(op.read_completed_at, v.source_metadata_json->'source'->>'source_read_completed_at')
            AS read_completed_at
        FROM mda_medcase_info i
        JOIN encounter_versions v ON v.uploaded_by=%s AND v.source_kind='mda_medcase'
            AND v.source_metadata_json->'source'->>'source_record_key'=i.id
            AND v.source_metadata_json->'source'->>'inst_id'=i.instid
        JOIN documents d ON d.document_id=v.document_id AND d.owner_kind='encounter'
        JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_snapshot'
        LEFT JOIN encounters e ON e.encounter_id=v.encounter_id
        LEFT JOIN document_parse_runs p ON p.parse_run_id=v.parse_run_id
        LEFT JOIN LATERAL (
            SELECT s.operation_id, s.started_at, s.status,
                s.source_identity_json->>'read_completed_at' AS read_completed_at
            FROM patient_record_snapshot_imports s
            WHERE s.actor_id=v.uploaded_by AND s.version_id=v.version_id
              AND s.source_identity_json->>'source_record_key'=i.id
              AND s.source_identity_json->>'inst_id'=i.instid
            ORDER BY s.started_at DESC, s.operation_id DESC LIMIT 1
        ) op ON TRUE
        WHERE i.id=ANY(%s) AND (v.encounter_id IS NULL OR e.uploaded_by=v.uploaded_by)
        ORDER BY v.created_at DESC, v.version_id DESC""", (user_id, list(states)))

    latest = {}
    for version in versions:
        case_id = version["medcase_id"]
        state = states[case_id]
        if state["version_id"]:
            continue
        state["has_version"] = True
        newest = case_id not in latest
        if newest:
            latest[case_id] = version
            state["last_read_at"] = version["read_completed_at"]
        if version["status"] != "active":
            if newest:
                state["status"] = "voided"
            continue
        view = patient_record_versions.list_processing_view(conn, version)
        recognition, classification = view["recognition"], view["classification"]
        if newest:
            if (version["read_status"] == "failed" or version["parse_status"] == "failed"
                    or classification["status"] == "failed"):
                state["status"] = "failed"
            elif not version["encounter_id"]:
                state["status"] = "needs_manual"
            else:
                state["status"] = "processing"
        if version["encounter_id"] and recognition.get("is_readable") and classification["run_ready"]:
            state.update(version_id=version["version_id"], encounter_id=version["encounter_id"],
                         using_previous=not newest)
            if newest:
                state["status"] = "succeeded"

    jobs = fetch_all(conn, """SELECT DISTINCT ON (i.id) j.*, i.id AS medcase_id
        FROM mda_medcase_info i JOIN medcase_auto_read_jobs j
          ON j.inst_id=i.instid AND j.actor_id=%s AND
            (j.source_record_id=i.id OR (j.source_record_id IS NULL AND j.kind<>'manual'
             AND j.mc_code=i.mc_code AND j.status IN ('submitting','waiting_remote','submission_unknown')))
        WHERE i.id=ANY(%s) ORDER BY i.id, j.created_at DESC, j.job_id DESC""",
        (user_id, list(states)))
    automatic_enabled = medcase_auto_read_service.enabled()
    processing_ids = [j["version_id"] for j in jobs if j["status"] == "processing" and j["version_id"]]
    running_versions = set()
    if processing_ids:
        running_versions = {row["version_id"] for row in fetch_all(conn, """SELECT version_id
            FROM patient_record_snapshot_imports WHERE version_id=ANY(%s) AND status='running'
                AND lease_token IS NOT NULL AND lease_until>%s
            UNION SELECT version_id FROM encounter_fact_generations
            WHERE version_id=ANY(%s) AND status='running' AND lease_token IS NOT NULL AND lease_until>%s""",
            (processing_ids, now, processing_ids, now))}
    for job in jobs:
        case_id = job["medcase_id"]
        state = states[case_id]
        version = latest.get(case_id)
        # A later read from the patient-record centre supersedes a stale job receipt.
        if (version and version["operation_id"] != job["operation_id"]
                and version["read_started_at"] > job["created_at"]):
            continue
        state["job"] = medcase_auto_read_service.job_view(job)
        status = job["status"]
        if status == "succeeded":
            continue
        if status in {"needs_manual", "processing"} and job["version_id"] == state["version_id"] and state["version_id"]:
            state["status"] = "succeeded"
            continue
        if job["kind"] != "manual" and not automatic_enabled and status in ACTIVE_STATUSES:
            status = "paused"
        elif status == "running" and (not job["lease_token"] or job["lease_until"] <= now):
            status = "queued"
        elif status == "processing" and job["version_id"] not in running_versions:
            status = "waiting_processing"
        state["status"] = status
        state["using_previous"] = bool(state["version_id"] and (
            job["version_id"] != state["version_id"] or status == "failed"
        ))
    for state in states.values():
        if state["status"] == "processing" and (not state["job"] or state["job"]["status"] == "succeeded"):
            state["status"] = "not_ready"
    return states


def require_case_version(conn, user, case_id):
    from app.services.patient_record_run_context import authorized_version

    state = read_states(conn, user.user_id, [case_id]).get(case_id)
    if not state or not state["version_id"]:
        raise HTTPException(409, NOT_READY)
    version, _ = authorized_version(conn, state["encounter_id"], state["version_id"], user, lock=True)
    if version["uploaded_by"] != user.user_id or not version_ready(conn, version):
        raise HTTPException(409, NOT_READY)
    return state
