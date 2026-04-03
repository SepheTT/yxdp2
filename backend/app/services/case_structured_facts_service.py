from __future__ import annotations

from typing import Any

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso

ALLOWED_STRUCTURED_STATUSES = {"pending", "ready", "partial", "failed"}


def _normalize_structured_status(value: str | None) -> str:
    normalized = str(value or "pending").strip().lower()
    if normalized not in ALLOWED_STRUCTURED_STATUSES:
        return "pending"
    return normalized


def persist_case_structured_facts_snapshot(
    conn: Any,
    *,
    case_id: str,
    case_version: int,
    run_id: str | None,
    patient_facts: dict[str, Any] | None,
    clinical_facts: dict[str, Any] | None,
    structured_status: str,
    error_text: str | None = None,
) -> None:
    status = _normalize_structured_status(structured_status)
    patient_payload = patient_facts if isinstance(patient_facts, dict) else {}
    clinical_payload = clinical_facts if isinstance(clinical_facts, dict) else {}
    normalized_error = str(error_text or "").strip()[:2000] or None
    now = utc_now_iso()

    existing = fetch_one(
        conn,
        "SELECT case_id, case_version, structured_status FROM case_structured_facts WHERE case_id = %s",
        (case_id,),
    )
    existing_status = _normalize_structured_status((existing or {}).get("structured_status"))
    preserve_existing_ready = bool(existing and existing_status == "ready" and status != "ready")

    if not preserve_existing_ready:
        execute(
            conn,
            """
            INSERT INTO case_structured_facts(
              case_id, case_version, patient_facts_json, clinical_facts_json,
              source_run_id, structured_status, error_text, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (case_id) DO UPDATE SET
              case_version = EXCLUDED.case_version,
              patient_facts_json = EXCLUDED.patient_facts_json,
              clinical_facts_json = EXCLUDED.clinical_facts_json,
              source_run_id = EXCLUDED.source_run_id,
              structured_status = EXCLUDED.structured_status,
              error_text = EXCLUDED.error_text,
              updated_at = EXCLUDED.updated_at
            """,
            (
                case_id,
                int(case_version or 1),
                dumps_json(patient_payload),
                dumps_json(clinical_payload),
                run_id,
                status,
                normalized_error,
                now,
                now,
            ),
        )

    if status == "ready":
        execute(
            conn,
            "UPDATE review_cases SET last_structured_at = %s, last_ingest_error_text = NULL WHERE case_id = %s",
            (now, case_id),
        )
        return

    if normalized_error:
        execute(
            conn,
            "UPDATE review_cases SET last_ingest_error_text = %s WHERE case_id = %s",
            (normalized_error, case_id),
        )

