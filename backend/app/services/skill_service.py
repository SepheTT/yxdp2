from __future__ import annotations

import uuid
from typing import Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.skills_runtime.compiler import compile_skill
from app.skills_runtime.validator import validate_compiled_skill


def _hydrate_version(row: dict) -> dict:
    item = dict(row)
    item["input_schema"] = loads_json(item.pop("input_schema_json"), {})
    item["output_schema"] = loads_json(item.pop("output_schema_json"), {})
    item["rule_templates"] = loads_json(item.pop("rule_templates_json"), [])
    item["risk_mapping_rules"] = loads_json(item.pop("risk_mapping_rules_json"), [])
    item["compiled_dsl"] = loads_json(item.pop("compiled_dsl_json"), {})
    item["validation_messages"] = loads_json(item.pop("validation_messages_json"), [])
    item["is_published"] = bool(item.get("is_published"))
    return item


def list_skills(conn, category: Optional[str] = None, status: Optional[str] = None, keyword: Optional[str] = None) -> list[dict]:
    query = "SELECT * FROM skills WHERE 1=1"
    params: list[str] = []

    if category:
        query += " AND skill_category = ?"
        params.append(category)
    if status:
        query += " AND status = ?"
        params.append(status)
    if keyword:
        query += " AND (skill_name LIKE ? OR skill_code LIKE ?)"
        params.extend([f"%{keyword}%", f"%{keyword}%"])

    query += " ORDER BY updated_at DESC"
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        version = fetch_one(
            conn,
            "SELECT version_label FROM skill_versions WHERE skill_id = ? ORDER BY created_at DESC LIMIT 1",
            (row["skill_id"],),
        )
        published = fetch_one(
            conn,
            """
            SELECT version_label
            FROM skill_versions
            WHERE skill_id = ? AND is_published = 1
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (row["skill_id"],),
        )
        row["current_version"] = published["version_label"] if published else (version["version_label"] if version else None)
        row["published_version"] = published["version_label"] if published else None
    return rows


def get_skill_detail(conn, skill_id: str) -> Optional[dict]:
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = ?", (skill_id,))
    if not skill:
        return None

    published = fetch_one(
        conn,
        """
        SELECT version_label
        FROM skill_versions
        WHERE skill_id = ? AND is_published = 1
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    latest = fetch_one(
        conn,
        """
        SELECT version_label
        FROM skill_versions
        WHERE skill_id = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )

    skill["current_version"] = published["version_label"] if published else (latest["version_label"] if latest else None)
    skill["published_version"] = published["version_label"] if published else None
    return skill


def list_skill_versions(conn, skill_id: str) -> list[dict]:
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = ?", (skill_id,)):
        raise ValueError("skill not found")

    rows = fetch_all(
        conn,
        """
        SELECT *
        FROM skill_versions
        WHERE skill_id = ?
        ORDER BY created_at DESC
        """,
        (skill_id,),
    )
    return [_hydrate_version(row) for row in rows]


def create_skill(conn, payload: dict) -> str:
    now = utc_now_iso()
    skill_id = str(uuid.uuid4())

    execute(
        conn,
        """
        INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            skill_id,
            payload["skill_name"],
            payload["skill_code"],
            payload["skill_category"],
            payload["applicable_review_type"],
            "draft",
            now,
            now,
        ),
    )
    return skill_id


def create_skill_version(conn, skill_id: str, payload: dict) -> str:
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = ?", (skill_id,)):
        raise ValueError("skill not found")

    version_id = str(uuid.uuid4())
    version_label = payload.get("version_label") or f"draft-{utc_now_iso()}"

    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          contraindication_notes, input_schema_json, output_schema_json,
          rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
          validation_result, validation_messages_json, is_published, release_note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            version_id,
            skill_id,
            version_label,
            payload.get("clinical_intent"),
            payload.get("logic_notes"),
            payload.get("contraindication_notes"),
            dumps_json(payload.get("input_schema", {})),
            dumps_json(payload.get("output_schema", {})),
            dumps_json(payload.get("rule_templates", [])),
            dumps_json(payload.get("risk_mapping_rules", [])),
            dumps_json({}),
            "warn",
            dumps_json(["not compiled"]),
            0,
            None,
            utc_now_iso(),
        ),
    )
    return version_id


def compile_version(conn, skill_id: str, version_id: str) -> dict:
    row = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_id = ? AND skill_version_id = ?",
        (skill_id, version_id),
    )
    if not row:
        raise ValueError("version not found")

    payload = {
        "clinical_intent": row["clinical_intent"],
        "logic_notes": row["logic_notes"],
        "rule_templates": loads_json(row["rule_templates_json"], []),
        "risk_mapping_rules": loads_json(row["risk_mapping_rules_json"], []),
    }

    dsl = compile_skill(payload)
    validation_result, validation_messages = validate_compiled_skill(dsl)

    execute(
        conn,
        """
        UPDATE skill_versions
        SET compiled_dsl_json = ?, validation_result = ?, validation_messages_json = ?
        WHERE skill_version_id = ?
        """,
        (dumps_json(dsl), validation_result, dumps_json(validation_messages), version_id),
    )

    return {
        "compiled_dsl": dsl,
        "validation_result": validation_result,
        "validation_messages": validation_messages,
    }


def validate_version(conn, skill_id: str, version_id: str, dsl: dict) -> dict:
    row = fetch_one(
        conn,
        "SELECT skill_version_id FROM skill_versions WHERE skill_id = ? AND skill_version_id = ?",
        (skill_id, version_id),
    )
    if not row:
        raise ValueError("version not found")

    result, messages = validate_compiled_skill(dsl)
    execute(
        conn,
        "UPDATE skill_versions SET validation_result = ?, validation_messages_json = ? WHERE skill_version_id = ?",
        (result, dumps_json(messages), version_id),
    )
    return {"validation_result": result, "validation_messages": messages}


def publish_version(conn, skill_id: str, version_id: str, release_note: Optional[str]) -> None:
    version = fetch_one(
        conn,
        "SELECT validation_result FROM skill_versions WHERE skill_id = ? AND skill_version_id = ?",
        (skill_id, version_id),
    )
    if not version:
        raise ValueError("version not found")

    sandbox = fetch_one(
        conn,
        """
        SELECT passed FROM sandbox_runs
        WHERE skill_version_id = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (version_id,),
    )
    if not sandbox or int(sandbox["passed"]) != 1:
        raise ValueError("latest sandbox run must pass before publish")

    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = ?", (skill_id,))
    execute(
        conn,
        """
        UPDATE skill_versions
        SET is_published = 1, release_note = ?
        WHERE skill_id = ? AND skill_version_id = ?
        """,
        (release_note, skill_id, version_id),
    )
    execute(conn, "UPDATE skills SET status = ?, updated_at = ? WHERE skill_id = ?", ("published", utc_now_iso(), skill_id))


def rollback_skill(conn, skill_id: str, target_version: str) -> None:
    row = fetch_one(
        conn,
        "SELECT skill_version_id FROM skill_versions WHERE skill_id = ? AND version_label = ?",
        (skill_id, target_version),
    )
    if not row:
        raise ValueError("target version not found")

    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = ?", (skill_id,))
    execute(conn, "UPDATE skill_versions SET is_published = 1 WHERE skill_version_id = ?", (row["skill_version_id"],))
    execute(conn, "UPDATE skills SET status = ?, updated_at = ? WHERE skill_id = ?", ("published", utc_now_iso(), skill_id))
