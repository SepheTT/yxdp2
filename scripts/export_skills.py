#!/usr/bin/env python3
"""Export all skills (+ published versions + market listings + KB bindings) to a JSON seed file.

Usage:
    cd backend && python -m scripts.export_skills          # from backend dir
    python scripts/export_skills.py                        # from project root

Output: storage/skill-seeds/skills_seed.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# Ensure backend is on sys.path
backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.config import get_settings
from app.core.database import fetch_all


def _json_safe(val):
    """Parse JSON string fields into objects for cleaner output."""
    if val is None:
        return None
    if isinstance(val, str):
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            return val
    return val


def export_skills() -> dict:
    import psycopg
    from psycopg.rows import dict_row

    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)

    # 1. Export all non-archived skills
    skills = fetch_all(
        conn,
        """SELECT skill_id, skill_name, skill_code, skill_category,
                  applicable_review_type, status, execution_profile,
                  owner_user_id, visibility_scope, department_id
           FROM skills
           WHERE status != 'archived'
           ORDER BY skill_name""",
    )
    skill_ids = [s["skill_id"] for s in skills]
    if not skill_ids:
        print("No skills to export")
        conn.close()
        return {"skills": [], "versions": [], "listings": [], "kb_bindings": []}

    ph = ",".join(["%s"] * len(skill_ids))

    # 2. Export published versions (one per skill — the latest published)
    versions = fetch_all(
        conn,
        f"""SELECT DISTINCT ON (skill_id)
                   skill_version_id, skill_id, version_label, clinical_intent,
                   logic_notes, contraindication_notes,
                   input_schema_json, output_schema_json,
                   rule_templates_json, risk_mapping_rules_json,
                   compiled_dsl_json, validation_result, validation_messages_json,
                   is_published, release_note, pack_format,
                   runtime_mode, agent_policy_json, execution_protocol,
                   bundle_root_path, source_ref,
                   compatibility_status, bundle_status
            FROM skill_versions
            WHERE skill_id IN ({ph}) AND is_published = 1
            ORDER BY skill_id, created_at DESC""",
        tuple(skill_ids),
    )

    # 3. Export market listings
    listings = fetch_all(
        conn,
        f"""SELECT listing_id, skill_id, version_id, status,
                   trust_level, source_type, source_ref,
                   display_name, display_description
            FROM skill_market_listings
            WHERE skill_id IN ({ph}) AND status = 'published'""",
        tuple(skill_ids),
    )

    # 4. Export KB bindings
    kb_bindings = fetch_all(
        conn,
        f"""SELECT binding_id, skill_id, doc_id, binding_role, enabled
            FROM skill_kb_bindings
            WHERE skill_id IN ({ph})""",
        tuple(skill_ids),
    )

    conn.close()

    # Parse JSON string fields
    json_fields_version = [
        "input_schema_json", "output_schema_json", "rule_templates_json",
        "risk_mapping_rules_json", "compiled_dsl_json", "validation_messages_json",
        "agent_policy_json",
    ]
    for v in versions:
        for f in json_fields_version:
            v[f] = _json_safe(v.get(f))

    return {
        "export_version": 1,
        "skill_count": len(skills),
        "skills": [dict(s) for s in skills],
        "versions": [dict(v) for v in versions],
        "listings": [dict(l) for l in listings],
        "kb_bindings": [dict(b) for b in kb_bindings],
    }


def main():
    output_dir = Path(__file__).resolve().parent.parent / "storage" / "skill-seeds"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / "skills_seed.json"

    data = export_skills()
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)

    print(f"Exported {data['skill_count']} skills to {output_file}")
    print(f"  Versions: {len(data['versions'])}")
    print(f"  Listings: {len(data['listings'])}")
    print(f"  KB bindings: {len(data['kb_bindings'])}")


if __name__ == "__main__":
    main()
