from __future__ import annotations

import uuid

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.skills_runtime.validator import validate_compiled_skill


def run_sandbox(conn, payload: dict) -> dict:
    version = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = ?", (payload["skill_version_id"],))
    if not version:
        raise ValueError("skill_version_id not found")

    if not fetch_one(conn, "SELECT file_id FROM files WHERE file_id = ?", (payload["test_file_id"],)):
        raise ValueError("test_file_id not found")

    dsl = __import__("json").loads(version["compiled_dsl_json"] or "{}") if version.get("compiled_dsl_json") else {}
    result, messages = validate_compiled_skill(dsl)

    hard_blockers: list[str] = []
    if result == "error":
        hard_blockers.append("compiled dsl invalid")

    response = {
        "matched_rules": dsl.get("rules", []),
        "generated_findings": [],
        "evidence_hits": [],
        "warnings": messages,
        "hard_blockers": hard_blockers,
    }

    execute(
        conn,
        """
        INSERT INTO sandbox_runs(
          sandbox_run_id, skill_version_id, test_file_id, kb_snapshot_id,
          run_mode, passed, response_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            payload["skill_version_id"],
            payload["test_file_id"],
            payload.get("kb_snapshot_id"),
            payload.get("run_mode", "quick"),
            0 if hard_blockers else 1,
            dumps_json(response),
            utc_now_iso(),
        ),
    )

    return response
