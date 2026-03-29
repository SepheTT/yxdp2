#!/usr/bin/env python3
"""Import skills from a JSON seed file into the database.

Usage:
    python scripts/import_skills.py                              # default seed file
    python scripts/import_skills.py --file path/to/seed.json     # custom seed file
    python scripts/import_skills.py --force                      # overwrite existing skills

Behavior:
    - By default, skips skills that already exist (matched by skill_code)
    - With --force, updates existing skills and versions
    - Preserves original skill_id/version_id to maintain consistency
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, fetch_all


def _dumps(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False)


def import_skills(seed_file: Path, *, force: bool = False):
    import psycopg
    from psycopg.rows import dict_row

    with open(seed_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)

    skills = data.get("skills", [])
    versions = data.get("versions", [])
    listings = data.get("listings", [])
    kb_bindings = data.get("kb_bindings", [])

    # Build lookup maps
    version_by_skill = {}
    for v in versions:
        version_by_skill[v["skill_id"]] = v

    listing_by_skill = {}
    for l in listings:
        listing_by_skill[l["skill_id"]] = l

    bindings_by_skill: dict[str, list] = {}
    for b in kb_bindings:
        bindings_by_skill.setdefault(b["skill_id"], []).append(b)

    created = 0
    skipped = 0
    updated = 0

    for skill in skills:
        sid = skill["skill_id"]
        existing = fetch_one(
            conn,
            "SELECT skill_id FROM skills WHERE skill_code = %s",
            (skill["skill_code"],),
        )

        if existing and not force:
            skipped += 1
            continue

        if existing:
            # Update existing skill
            execute(
                conn,
                """UPDATE skills SET
                     skill_name = %s, skill_category = %s,
                     applicable_review_type = %s, status = %s,
                     execution_profile = %s, visibility_scope = %s,
                     department_id = %s
                   WHERE skill_id = %s""",
                (
                    skill["skill_name"], skill.get("skill_category"),
                    skill.get("applicable_review_type"), skill["status"],
                    skill.get("execution_profile", "general_flexible"),
                    skill.get("visibility_scope", "system"),
                    skill.get("department_id"),
                    existing["skill_id"],
                ),
            )
            actual_sid = existing["skill_id"]
            updated += 1
        else:
            # Insert new skill
            execute(
                conn,
                """INSERT INTO skills(
                     skill_id, skill_name, skill_code, skill_category,
                     applicable_review_type, status, execution_profile,
                     owner_user_id, visibility_scope, department_id, created_at
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                (
                    sid, skill["skill_name"], skill["skill_code"],
                    skill.get("skill_category"),
                    skill.get("applicable_review_type"),
                    skill["status"],
                    skill.get("execution_profile", "general_flexible"),
                    skill.get("owner_user_id", "system"),
                    skill.get("visibility_scope", "system"),
                    skill.get("department_id"),
                ),
            )
            actual_sid = sid
            created += 1

        # Upsert version
        ver = version_by_skill.get(sid)
        if ver:
            existing_ver = fetch_one(
                conn,
                "SELECT skill_version_id FROM skill_versions WHERE skill_version_id = %s",
                (ver["skill_version_id"],),
            )
            if not existing_ver:
                execute(
                    conn,
                    """INSERT INTO skill_versions(
                         skill_version_id, skill_id, version_label, clinical_intent,
                         logic_notes, contraindication_notes,
                         input_schema_json, output_schema_json,
                         rule_templates_json, risk_mapping_rules_json,
                         compiled_dsl_json, validation_result, validation_messages_json,
                         is_published, release_note, pack_format,
                         runtime_mode, agent_policy_json, execution_protocol,
                         bundle_root_path, source_ref,
                         compatibility_status, bundle_status, created_at
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                    (
                        ver["skill_version_id"], actual_sid,
                        ver.get("version_label"), ver.get("clinical_intent"),
                        ver.get("logic_notes"), ver.get("contraindication_notes"),
                        _dumps(ver.get("input_schema_json")),
                        _dumps(ver.get("output_schema_json")),
                        _dumps(ver.get("rule_templates_json")),
                        _dumps(ver.get("risk_mapping_rules_json")),
                        _dumps(ver.get("compiled_dsl_json")),
                        ver.get("validation_result"),
                        _dumps(ver.get("validation_messages_json")),
                        1,  # is_published
                        ver.get("release_note"),
                        ver.get("pack_format"),
                        ver.get("runtime_mode"),
                        _dumps(ver.get("agent_policy_json")),
                        ver.get("execution_protocol"),
                        ver.get("bundle_root_path"),
                        ver.get("source_ref"),
                        ver.get("compatibility_status"),
                        ver.get("bundle_status"),
                    ),
                )

        # Upsert market listing
        lst = listing_by_skill.get(sid)
        if lst:
            existing_lst = fetch_one(
                conn,
                "SELECT listing_id FROM skill_market_listings WHERE listing_id = %s",
                (lst["listing_id"],),
            )
            if not existing_lst:
                execute(
                    conn,
                    """INSERT INTO skill_market_listings(
                         listing_id, skill_id, version_id, status,
                         trust_level, source_type, source_ref,
                         display_name, display_description, created_at
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())""",
                    (
                        lst["listing_id"], actual_sid,
                        lst.get("version_id"), lst.get("status", "published"),
                        lst.get("trust_level", "official"),
                        lst.get("source_type"), lst.get("source_ref"),
                        lst.get("display_name"), lst.get("display_description"),
                    ),
                )

        # Upsert KB bindings
        for b in bindings_by_skill.get(sid, []):
            existing_b = fetch_one(
                conn,
                "SELECT binding_id FROM skill_kb_bindings WHERE binding_id = %s",
                (b["binding_id"],),
            )
            if not existing_b:
                # Only insert if the doc_id exists
                doc_exists = fetch_one(
                    conn,
                    "SELECT doc_id FROM kb_documents WHERE doc_id = %s",
                    (b["doc_id"],),
                )
                if doc_exists:
                    execute(
                        conn,
                        """INSERT INTO skill_kb_bindings(
                             binding_id, skill_id, doc_id, binding_role, enabled, created_at
                           ) VALUES (%s,%s,%s,%s,%s,NOW())""",
                        (
                            b["binding_id"], actual_sid, b["doc_id"],
                            b.get("binding_role"), b.get("enabled", True),
                        ),
                    )

    conn.commit()
    conn.close()

    print(f"Import complete: {created} created, {updated} updated, {skipped} skipped")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Import skills from seed file")
    parser.add_argument("--file", "-f", type=str, default=None, help="Seed file path")
    parser.add_argument("--force", action="store_true", help="Overwrite existing skills")
    args = parser.parse_args()

    if args.file:
        seed_file = Path(args.file)
    else:
        seed_file = Path(__file__).resolve().parent.parent / "storage" / "skill-seeds" / "skills_seed.json"

    if not seed_file.exists():
        print(f"Seed file not found: {seed_file}")
        sys.exit(1)

    print(f"Importing from: {seed_file}")
    import_skills(seed_file, force=args.force)


if __name__ == "__main__":
    main()
