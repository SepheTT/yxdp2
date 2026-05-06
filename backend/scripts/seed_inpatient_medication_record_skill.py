#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.database import dumps_json, execute, fetch_one, get_conn, init_pool, utc_now_iso  # noqa: E402
from app.skill_runtime.blueprints import get_blueprint  # noqa: E402


def _unique_skill_code(conn, artifact_kind: str) -> str:
    for _ in range(8):
        code = f"{artifact_kind}_{uuid.uuid4().hex[:8]}"
        if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code = %s", (code,)):
            return code
    raise RuntimeError("skill_code_collision")


def main() -> int:
    init_pool()
    blueprint = get_blueprint("inpatient_medication_record")
    if not blueprint:
        raise RuntimeError("inpatient_medication_record blueprint missing")
    with get_conn() as conn:
        existing = fetch_one(
            conn,
            """
            SELECT s.skill_id
              FROM skills s
              JOIN skill_versions sv ON sv.skill_id = s.skill_id
             WHERE sv.output_object_types_json LIKE %s
               AND sv.authoring_bundle_json LIKE %s
               AND sv.is_published = 1
             ORDER BY s.created_at DESC
             LIMIT 1
            """,
            ("%review_artifact%", "%inpatient_medication_record%"),
        )
        if existing:
            print(existing["skill_id"])
            return 0

        now = utc_now_iso()
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        authoring_bundle = {
            "artifact_blueprint": blueprint,
            "blueprint_id": blueprint["blueprint_id"],
            "blueprint_version": blueprint["blueprint_version"],
            "input_asset_roles": [],
            "renderer_hint": {"format": "markdown"},
            "minimum_structure_checks": ["json_valid", "required_sections_present"],
        }
        compile_hash = hashlib.sha256(dumps_json(authoring_bundle).encode("utf-8")).hexdigest()
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category,
              applicable_review_type, skill_scope, capability_type, status,
              updated_by, created_at, updated_at, execution_profile, publish_restricted
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "住院药历生成 v0",
                _unique_skill_code(conn, "inpatient_medication_record"),
                "drug",
                "medication_analysis_case_review",
                "case",
                "medication_analysis",
                "published",
                "system",
                now,
                now,
                "medical_strict",
                False,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
              skill_config_json, reasoning_schema_json, compiled_dsl_json,
              validation_result, validation_messages_json, method_compile_hash,
              authoring_source, authoring_bundle_json, output_object_types_json,
              is_published, release_note, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1",
                blueprint["description"],
                "artifact-first v0 hardcoded blueprint",
                dumps_json({}),
                dumps_json({}),
                dumps_json({"rules": [], "artifact_first": True}),
                "valid",
                dumps_json([]),
                compile_hash,
                "artifact_blueprint_v0",
                dumps_json(authoring_bundle),
                dumps_json(["review_artifact"]),
                1,
                "seed artifact-first v0 inpatient medication record",
                now,
            ),
        )
        conn.commit()
        print(skill_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
