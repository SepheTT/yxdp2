from __future__ import annotations

import logging
import uuid

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)

DEFAULT_SKILLS = [
    ("stroke-med-v1", "脑卒中点评", "stroke_medication_review"),
    ("pneumonia-med-v1", "肺炎点评", "pneumonia_medication_review"),
    ("ppi-med-v1", "PPI点评", "ppi_medication_review"),
    ("abx-med-v1", "抗菌药点评", "antibiotic_medication_review"),
]


def ensure_seed_data(conn) -> None:
    now = utc_now_iso()

    # ── PR1-RBAC: Seed admin user if users table is empty ──
    user_count = fetch_one(conn, "SELECT COUNT(*) AS cnt FROM users", ())
    if user_count and user_count["cnt"] == 0:
        import secrets as _secrets
        from app.services.auth_service import create_user

        settings = get_settings()
        password = settings.initial_admin_password
        generated = False
        if not password:
            password = _secrets.token_urlsafe(16)
            generated = True
        # Use "admin" as user_id to match hardcoded checks in skill_eval.py
        # (_check_owner_or_admin uses user_id == "admin") and skills.py
        # (updated_by = "admin" on import). PR2 will replace these with role checks.
        create_user(
            conn,
            user_id="admin",
            username=settings.initial_admin_username,
            password=password,
            role="admin",
            display_name="系统管理员",
        )
        if generated:
            logger.warning(
                "Admin user '%s' created with generated password: %s  "
                "— set INITIAL_ADMIN_PASSWORD to control this.",
                settings.initial_admin_username,
                password,
            )
        else:
            logger.warning(
                "Admin user '%s' created. Change password immediately!",
                settings.initial_admin_username,
            )

    # ── Seed default skills ──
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

    # ── Nanobot gateway identity binding ──
    # UPSERT: insert or fix stale/inactive record. Role = 'member' (was 'reviewer').
    execute(
        conn,
        """
        INSERT INTO im_user_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, 'nanobot', 'gateway', 'nanobot-gateway',
                  'member', 'Nanobot Gateway', true, %s, %s)
        ON CONFLICT (im_platform, im_user_id) DO UPDATE SET
            role = 'member',
            is_active = true,
            platform_user_id = EXCLUDED.platform_user_id,
            display_name = EXCLUDED.display_name,
            updated_at = EXCLUDED.updated_at
        """,
        (str(uuid.uuid4()), now, now),
    )
