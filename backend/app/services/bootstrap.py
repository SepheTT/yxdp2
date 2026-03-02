from __future__ import annotations

import uuid

from app.core.database import execute, fetch_one, utc_now_iso

DEFAULT_SKILLS = [
    ("stroke-med-v1", "脑卒中点评", "stroke_medication_review"),
    ("pneumonia-med-v1", "肺炎点评", "pneumonia_medication_review"),
    ("ppi-med-v1", "PPI点评", "ppi_medication_review"),
    ("abx-med-v1", "抗菌药点评", "antibiotic_medication_review"),
]


def ensure_seed_data(conn) -> None:
    now = utc_now_iso()
    for skill_code, skill_name, review_type in DEFAULT_SKILLS:
        skill = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code = %s", (skill_code,))
        if skill:
            continue

        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())

        execute(
            conn,
            """
            INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                skill_name,
                skill_code,
                "drug",
                review_type,
                "published",
                now,
                now,
            ),
        )

        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent,
              logic_notes, contraindication_notes, input_schema_json,
              output_schema_json, rule_templates_json, risk_mapping_rules_json,
              compiled_dsl_json, validation_result, validation_messages_json,
              is_published, release_note, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1.0.0",
                "Bootstrap published version",
                "Bootstrap rule set",
                None,
                "{}",
                "{}",
                "[]",
                "[]",
                '{"rules": []}',
                "pass",
                "[]",
                1,
                "seed",
                now,
            ),
        )

    # Nanobot gateway identity binding (for HMAC proxy fixed identity)
    # UPSERT: insert or fix stale/inactive record
    execute(
        conn,
        """
        INSERT INTO im_user_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, 'nanobot', 'gateway', 'nanobot-gateway',
                  'reviewer', 'Nanobot Gateway', true, %s, %s)
        ON CONFLICT (im_platform, im_user_id) DO UPDATE SET
            role = 'reviewer',
            is_active = true,
            platform_user_id = EXCLUDED.platform_user_id,
            display_name = EXCLUDED.display_name,
            updated_at = EXCLUDED.updated_at
        """,
        (str(uuid.uuid4()), now, now),
    )
