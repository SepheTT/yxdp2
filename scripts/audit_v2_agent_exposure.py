#!/usr/bin/env python3
"""Generate the Phase 0 Agent exposure audit from the live PostgreSQL data.

The script is intentionally read-only. It evaluates the current Skill rows,
published versions, installs, listings, launch/output contracts, hidden platform
substrate and the existing runtime resolver for one representative member.
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.services.agent_exposure_service import evaluate_agent_exposure


def build_audit(conn: Any, representative_user_id: str) -> dict[str, Any]:
    representative_user = conn.execute(
        """SELECT user_id, role, department, is_department_head, is_clinical_reviewer
             FROM users WHERE user_id = %s""",
        (representative_user_id,),
    ).fetchone()
    if not representative_user:
        raise ValueError("representative user does not exist")
    if representative_user.get("role") != "member":
        raise ValueError("representative user must have role=member")

    profile_column_exists = bool(
        conn.execute(
            """SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema()
                 AND table_name = 'skills'
                 AND column_name = 'agent_product_profile_json'"""
        ).fetchone()
    )
    if not profile_column_exists:
        raise RuntimeError("Phase 1 migration missing: skills.agent_product_profile_json")
    skills = conn.execute(
        """SELECT s.skill_id
              FROM skills s
             WHERE s.status = 'published'
               AND NULLIF(BTRIM(COALESCE(s.archived_at, '')), '') IS NULL
             ORDER BY s.skill_id"""
    ).fetchall()

    details: list[dict[str, Any]] = []
    reason_counts: Counter[str] = Counter()
    for raw_skill in skills:
        skill_id = str(raw_skill["skill_id"])
        diagnostic = evaluate_agent_exposure(
            conn,
            skill_id,
            subject={
                "user_id": representative_user_id,
                "role": "member",
                "department": representative_user.get("department"),
                "is_department_head": bool(representative_user.get("is_department_head")),
                "is_clinical_reviewer": bool(representative_user.get("is_clinical_reviewer")),
                "simulated": True,
                "simulation_authorizes_launch": False,
            },
        )
        reasons = list(diagnostic.get("reason_codes") or [])
        reason_counts.update(reasons)
        active_install_count = conn.execute(
            "SELECT COUNT(*) AS count FROM skill_installs WHERE installed_skill_id = %s AND status = 'active'",
            (skill_id,),
        ).fetchone()["count"]
        published_listing_count = conn.execute(
            "SELECT COUNT(*) AS count FROM skill_market_listings WHERE skill_id = %s AND status = 'published'",
            (skill_id,),
        ).fetchone()["count"]
        version = None
        diagnostic_version_id = diagnostic.get("diagnostic_version_id")
        if diagnostic_version_id:
            version = conn.execute(
                """SELECT runtime_mode, runtime_adapter, bundle_status, runtime_status
                     FROM skill_versions WHERE skill_version_id = %s""",
                (diagnostic_version_id,),
            ).fetchone()
        details.append(
            {
                "skill_id": skill_id,
                "skill_name": diagnostic.get("skill_name"),
                "status": diagnostic.get("status"),
                "visibility_scope": diagnostic.get("visibility_scope"),
                "published_version_count": diagnostic.get("published_version_count"),
                "resolved_version_id": diagnostic.get("resolved_version_id"),
                "diagnostic_version_id": diagnostic_version_id,
                "runtime_mode": version.get("runtime_mode") if version else None,
                "runtime_adapter": version.get("runtime_adapter") if version else None,
                "entry_shell_policy": diagnostic.get("entry_shell_policy"),
                "bundle_status": version.get("bundle_status") if version else None,
                "runtime_status": version.get("runtime_status") if version else None,
                "launch_contract": diagnostic.get("launch_contract"),
                "output_object_types": diagnostic.get("output_object_types") or [],
                "active_install_count": active_install_count,
                "stale_pin_count": 1 if "stale_version_pin" in reasons else 0,
                "published_listing_count": published_listing_count,
                "representative_member_policy": {
                    "can_run": bool(diagnostic.get("runtime_can_run")),
                    "reason": diagnostic.get("raw_resolver_reason"),
                    "relationship": diagnostic.get("relationship"),
                    "requires_install": "install_required" in reasons,
                },
                "eligible_now": bool(diagnostic.get("eligible")),
                "reason_codes": reasons,
                "remediation": diagnostic.get("remediation") or [],
            }
        )

    total = len(details)
    summary = {
        "active_published_skill_count": total,
        "eligible_now_count": sum(1 for row in details if row["eligible_now"]),
        "profile_column_exists": profile_column_exists,
        "published_listing_skill_count": sum(1 for row in details if row["published_listing_count"] > 0),
        "representative_member_read_visible_count": sum(
            1 for row in details if "permission_denied" not in row["reason_codes"]
        ),
        "representative_member_can_run_count": sum(
            1 for row in details if row["representative_member_policy"]["can_run"]
        ),
        "reason_counts": dict(sorted(reason_counts.items())),
    }
    assert summary["active_published_skill_count"] == len(details)
    assert summary["eligible_now_count"] == sum(1 for row in details if not row["reason_codes"])
    for reason, count in summary["reason_counts"].items():
        assert count == sum(1 for row in details if reason in row["reason_codes"])

    return {
        "schema_version": "v2_agent_exposure_audit_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database_dsn_redacted": True,
        "read_only": True,
        "representative_member_user_id": representative_user_id,
        "selection_scope": "active published skills (status=published and archived_at blank)",
        "summary": summary,
        "skills": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dsn",
        default=os.environ.get(
            "PG_DSN",
            "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review",
        ),
    )
    parser.add_argument("--representative-user-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        audit = build_audit(conn, args.representative_user_id)
    args.output.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
