from __future__ import annotations

from typing import Any

from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso


TERMINAL_CASE_SKILL_RUN_STATUSES = {"succeeded", "failed", "cancelled"}


def selected_skills_for_review(conn: Any, review_run_id: str) -> list[dict[str, Any]]:
    row = fetch_one(
        conn,
        "SELECT selected_skills_json, skill_ids_json FROM review_runs WHERE run_id = %s",
        (review_run_id,),
    )
    if not row:
        raise ValueError("review_run not found")
    selected = loads_json(row.get("selected_skills_json"), [])
    if isinstance(selected, list) and selected:
        return _validate_selected_skills(selected)
    raise ValueError("selected_skills_json is required for v1 orchestration")


def freeze_catalog_snapshot_for_review(conn: Any, review_run_id: str) -> str | None:
    """Freeze the active catalog hash once per review run.

    A review must not switch catalog snapshots halfway through multi-skill
    execution or per-skill retry. New reviews can pick up a newer catalog hash.
    """
    row = fetch_one(
        conn,
        "SELECT catalog_snapshot_hash FROM review_runs WHERE run_id = %s",
        (review_run_id,),
    )
    existing = str((row or {}).get("catalog_snapshot_hash") or "").strip()
    if existing:
        return existing

    from app.qc_rules.loader import load_active_catalog

    catalog = load_active_catalog(include_inactive=False)
    catalog_hash = str(catalog.get("catalog_hash") or "").strip() or None
    if not catalog_hash:
        return None
    execute(
        conn,
        """
        UPDATE review_runs
           SET catalog_snapshot_hash = COALESCE(catalog_snapshot_hash, %s)
         WHERE run_id = %s
        """,
        (catalog_hash, review_run_id),
    )
    return catalog_hash


def fetch_case_skill_runs(
    conn: Any,
    review_run_id: str,
    *,
    attempt_no: int | None = None,
    is_active: bool | None = None,
) -> list[dict[str, Any]]:
    where = ["review_run_id = %s"]
    params: list[Any] = [review_run_id]
    if attempt_no is not None:
        where.append("attempt_no = %s")
        params.append(attempt_no)
    if is_active is not None:
        where.append("is_active = %s")
        params.append(is_active)
    return fetch_all(
        conn,
        f"""
        SELECT case_skill_run_id, review_run_id, skill_id, capability_type, status,
               sequence_no, attempt_no, is_active, superseded_by, catalog_hash,
               started_at, completed_at, error_text, execution_path
          FROM case_skill_run
         WHERE {' AND '.join(where)}
         ORDER BY sequence_no ASC, attempt_no ASC, case_skill_run_id ASC
        """,
        tuple(params),
    )


def deactivate_orphan_case_skill_runs(
    conn: Any,
    review_run_id: str,
    selected_skills: list[dict[str, Any]],
) -> list[str]:
    """Mark active case_skill_runs whose skill_id is not in selected_skills as inactive.

    Today selected_skills is per-review immutable, so this guard is normally a
    no-op. It exists so a future selected-skills editing interface, or a manual
    DB tweak, cannot leave stale active rows pointing at skills that have been
    removed from the review.

    Active rows with NULL skill_id are also deactivated: they cannot match any
    selected skill, and leaving them active would let the worker iterate over a
    blank-skill row and misattribute findings/artifacts.
    """
    selected = _validate_selected_skills(selected_skills)
    selected_ids = sorted({item["skill_id"] for item in selected})
    if not selected_ids:
        return []
    placeholders = ",".join(["%s"] * len(selected_ids))
    rows = fetch_all(
        conn,
        f"""
        SELECT case_skill_run_id
          FROM case_skill_run
         WHERE review_run_id = %s
           AND is_active = TRUE
           AND (skill_id IS NULL OR skill_id NOT IN ({placeholders}))
        """,
        (review_run_id, *selected_ids),
    )
    if not rows:
        return []
    orphan_ids = [str(row.get("case_skill_run_id") or "") for row in rows if row.get("case_skill_run_id")]
    execute(
        conn,
        f"""
        UPDATE qc_run
           SET is_active = FALSE
         WHERE review_run_id = %s
           AND is_active = TRUE
           AND (skill_id IS NULL OR skill_id NOT IN ({placeholders}))
        """,
        (review_run_id, *selected_ids),
    )
    return orphan_ids


def ensure_initial_case_skill_runs(
    conn: Any,
    review_run_id: str,
    selected_skills: list[dict[str, Any]],
    *,
    catalog_hash: str | None = None,
) -> list[dict[str, Any]]:
    """Create attempt_no=1 rows once; on retry/re-entry, return existing rows."""
    selected = _validate_selected_skills(selected_skills)
    deactivate_orphan_case_skill_runs(conn, review_run_id, selected)
    existing = fetch_case_skill_runs(conn, review_run_id, is_active=True)
    existing_by_skill_id = {
        str(row.get("skill_id") or ""): row
        for row in existing
        if str(row.get("skill_id") or "")
    }
    for item in sorted(selected, key=lambda row: int(row["sequence_no"])):
        existing_row = existing_by_skill_id.get(str(item["skill_id"]))
        if existing_row:
            execute(
                conn,
                """
                UPDATE qc_run
                   SET capability_type = %s,
                       sequence_no = %s,
                       rulebase_version = COALESCE(rulebase_version, %s),
                       run_type = COALESCE(run_type, 'full'),
                       is_active = TRUE
                 WHERE qc_run_id = %s
                """,
                (
                    item["capability_type"],
                    int(item["sequence_no"]),
                    catalog_hash,
                    existing_row["case_skill_run_id"],
                ),
            )
            continue
        case_skill_run_id = _case_skill_run_id(review_run_id, str(item["skill_id"]), 1)
        execute(
            conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, run_type, rulebase_version,
              skill_id, capability_type, status, sequence_no, attempt_no,
              is_active, started_at, completed_at, error_text
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL, NULL)
            ON CONFLICT (review_run_id, skill_id, attempt_no) DO UPDATE SET
              capability_type = EXCLUDED.capability_type,
              sequence_no = EXCLUDED.sequence_no,
              is_active = TRUE
            """,
            (
                case_skill_run_id,
                review_run_id,
                "full",
                catalog_hash,
                item["skill_id"],
                item["capability_type"],
                "pending",
                int(item["sequence_no"]),
                1,
                True,
            ),
        )
    _mark_stale_running_pending(conn, review_run_id)
    return fetch_case_skill_runs(conn, review_run_id, is_active=True)


def create_retry_case_skill_run_attempt(
    conn: Any,
    review_run_id: str,
    case_skill_run_id: str,
) -> dict[str, Any]:
    old = fetch_one(
        conn,
        """
        SELECT qc_run_id AS case_skill_run_id, review_run_id, run_type, rulebase_version,
               skill_id, capability_type, status, sequence_no, attempt_no, is_active
          FROM qc_run
         WHERE review_run_id = %s
           AND qc_run_id = %s
         FOR UPDATE
        """,
        (review_run_id, case_skill_run_id),
    )
    if not old:
        raise ValueError("case_skill_run not found")
    if not bool(old.get("is_active")):
        raise ValueError("case_skill_run is not active")
    if str(old.get("status") or "") not in {"failed", "cancelled"}:
        raise ValueError("only failed or cancelled case_skill_run can be retried")

    skill_id = str(old.get("skill_id") or "").strip()
    capability_type = str(old.get("capability_type") or "").strip()
    if not skill_id or not capability_type:
        raise ValueError("case_skill_run is missing skill identity")

    next_attempt = int(old.get("attempt_no") or 1) + 1
    latest = fetch_one(
        conn,
        """
        SELECT COALESCE(MAX(attempt_no), 0) AS max_attempt
          FROM qc_run
         WHERE review_run_id = %s
           AND skill_id = %s
        """,
        (review_run_id, skill_id),
    )
    next_attempt = max(next_attempt, int((latest or {}).get("max_attempt") or 0) + 1)
    new_id = _case_skill_run_id(review_run_id, skill_id, next_attempt)
    execute(
        conn,
        """
        INSERT INTO qc_run(
          qc_run_id, review_run_id, run_type, rulebase_version,
          skill_id, capability_type, status, sequence_no, attempt_no,
          is_active, started_at, completed_at, error_text
        ) VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s, %s, FALSE, NULL, NULL, NULL)
        """,
        (
            new_id,
            review_run_id,
            old.get("run_type") or "full",
            old.get("rulebase_version"),
            skill_id,
            capability_type,
            int(old.get("sequence_no") or 0),
            next_attempt,
        ),
    )
    execute(
        conn,
        """
        UPDATE qc_run
           SET is_active = FALSE,
               superseded_by = %s
         WHERE qc_run_id = %s
        """,
        (new_id, case_skill_run_id),
    )
    execute(
        conn,
        """
        UPDATE qc_run
           SET is_active = TRUE
         WHERE qc_run_id = %s
        """,
        (new_id,),
    )
    return {
        "case_skill_run_id": new_id,
        "review_run_id": review_run_id,
        "skill_id": skill_id,
        "capability_type": capability_type,
        "status": "pending",
        "sequence_no": int(old.get("sequence_no") or 0),
        "attempt_no": next_attempt,
        "is_active": True,
        "superseded_by": None,
        "catalog_hash": old.get("rulebase_version"),
    }


def mark_case_skill_run_execution_path(
    conn: Any,
    case_skill_run_id: str,
    execution_path: str,
) -> None:
    """Record which runner (V1 / V2 declarative) handled this case_skill_run."""
    if execution_path not in {"v1", "v2_declarative"}:
        raise ValueError(f"unsupported execution_path: {execution_path}")
    execute(
        conn,
        """
        UPDATE qc_run
           SET execution_path = %s
         WHERE qc_run_id = %s
        """,
        (execution_path, case_skill_run_id),
    )


def mark_case_skill_runs_running(conn: Any, case_skill_run_ids: list[str]) -> None:
    now = utc_now_iso()
    for case_skill_run_id in case_skill_run_ids:
        execute(
            conn,
            """
            UPDATE qc_run
               SET status = 'running',
                   started_at = COALESCE(started_at, %s),
                   completed_at = NULL,
                   error_text = NULL
             WHERE qc_run_id = %s
               AND status NOT IN ('succeeded', 'failed', 'cancelled')
            """,
            (now, case_skill_run_id),
        )


def mark_active_case_skill_runs_terminal(
    conn: Any,
    review_run_id: str,
    *,
    status: str,
    error_text: str | None = None,
) -> None:
    if status not in TERMINAL_CASE_SKILL_RUN_STATUSES:
        raise ValueError(f"unsupported terminal case_skill_run status: {status}")
    execute(
        conn,
        """
        UPDATE qc_run
           SET status = %s,
               completed_at = %s,
               error_text = %s
         WHERE review_run_id = %s
           AND is_active = TRUE
           AND status NOT IN ('succeeded', 'failed', 'cancelled')
        """,
        (status, utc_now_iso(), error_text, review_run_id),
    )


def mark_case_skill_run_terminal(
    conn: Any,
    case_skill_run_id: str,
    *,
    status: str,
    error_text: str | None = None,
) -> None:
    if status not in TERMINAL_CASE_SKILL_RUN_STATUSES:
        raise ValueError(f"unsupported terminal case_skill_run status: {status}")
    execute(
        conn,
        """
        UPDATE qc_run
           SET status = %s,
               completed_at = %s,
               error_text = %s
         WHERE qc_run_id = %s
           AND status NOT IN ('succeeded', 'failed', 'cancelled')
        """,
        (status, utc_now_iso(), error_text, case_skill_run_id),
    )


def aggregate_review_status_from_case_skill_runs(conn: Any, review_run_id: str) -> str:
    rows = fetch_case_skill_runs(conn, review_run_id, is_active=True)
    statuses = {str(row.get("status") or "") for row in rows}
    if not rows:
        return "failed"
    if "cancelled" in statuses:
        return "cancelled"
    if statuses == {"succeeded"}:
        return "success"
    if "succeeded" in statuses and statuses & {"failed", "cancelled"}:
        return "partial_failed"
    if statuses <= {"failed"}:
        return "failed"
    return "running"


def persist_review_aggregate_status(conn: Any, review_run_id: str) -> str:
    status = aggregate_review_status_from_case_skill_runs(conn, review_run_id)
    if status == "running":
        return status
    execute(
        conn,
        """
        UPDATE review_runs
           SET status = %s,
               ended_at = COALESCE(ended_at, %s)
         WHERE run_id = %s
           AND status NOT IN ('cancelled')
        """,
        (status, utc_now_iso(), review_run_id),
    )
    return status


def _mark_stale_running_pending(conn: Any, review_run_id: str) -> None:
    execute(
        conn,
        """
        UPDATE qc_run
           SET status = 'pending',
               error_text = COALESCE(error_text, 'worker_restart_resume')
         WHERE review_run_id = %s
           AND is_active = TRUE
           AND status = 'running'
        """,
        (review_run_id,),
    )


def _validate_selected_skills(selected_skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not selected_skills:
        raise ValueError("selected_skills must contain at least one skill")
    skill_ids: list[str] = []
    sequence_numbers: list[int] = []
    normalized: list[dict[str, Any]] = []
    for item in selected_skills:
        skill_id = str((item or {}).get("skill_id") or "").strip()
        capability_type = str((item or {}).get("capability_type") or "").strip()
        if not skill_id:
            raise ValueError("selected_skills contains blank skill_id")
        if not capability_type:
            raise ValueError(f"selected skill {skill_id} is missing capability_type")
        try:
            sequence_no = int((item or {}).get("sequence_no"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"selected skill {skill_id} has invalid sequence_no") from exc
        if sequence_no < 0:
            raise ValueError(f"selected skill {skill_id} has negative sequence_no")
        skill_ids.append(skill_id)
        sequence_numbers.append(sequence_no)
        normalized.append(
            {
                "skill_id": skill_id,
                "skill_version_id": (item or {}).get("skill_version_id"),
                "version_label": (item or {}).get("version_label"),
                "capability_type": capability_type,
                "sequence_no": sequence_no,
                "attempt_no": int((item or {}).get("attempt_no") or 1),
            }
        )
    if len(skill_ids) != len(set(skill_ids)):
        raise ValueError("selected_skills contains duplicate skill_id")
    if len(sequence_numbers) != len(set(sequence_numbers)):
        raise ValueError("selected_skills contains duplicate sequence_no")
    return normalized


def _case_skill_run_id(review_run_id: str, skill_id: str, attempt_no: int) -> str:
    return f"{review_run_id}::{skill_id}::attempt-{attempt_no}"
