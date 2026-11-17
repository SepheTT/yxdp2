"""Skill lifecycle management: archive, restore, guarded delete, impact analysis."""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from app.core.database import execute, fetch_all, fetch_one
from app.services.seed_skill_policy import seed_policy

logger = logging.getLogger(__name__)


# ─── Permission ──────────────────────────────────────────────────


def can_manage_skill_lifecycle(current_user: dict, skill: dict, *, allow_owner: bool = False) -> bool:
    """Check if user can archive/restore/delete this skill."""
    if current_user.get("role") == "admin":
        return True
    if (allow_owner and current_user.get('role') == 'member' and current_user.get('user_id')
            and current_user['user_id'] == (skill.get('owner_user_id') or skill.get('updated_by'))):
        return True
    if (
        current_user.get("is_department_head")
        and current_user.get("department")
        and skill.get("department_id")
        and current_user["department"] == skill["department_id"]
    ):
        return True
    return False


# ─── Impact ──────────────────────────────────────────────────────


def compute_lifecycle_impact(conn: Any, skill_id: str) -> dict:
    """Compute impact summary for a skill (archive/delete decision support)."""
    active_installs = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM skill_installs WHERE installed_skill_id = %s AND status = 'active'",
        (skill_id,),
    )
    archived_installs = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM skill_installs WHERE installed_skill_id = %s AND status = 'archived'",
        (skill_id,),
    )
    historical_runs = fetch_one(
        conn,
        """
        SELECT COUNT(*) AS cnt
        FROM production_skill_runs_view srv
        LEFT JOIN review_runs rr ON rr.run_id = srv.run_id
        LEFT JOIN general_runs gr ON gr.run_id = srv.run_id
        WHERE srv.skill_id = %s
          AND COALESCE(rr.external_run_id, gr.external_run_id) IS NULL
          AND (
                srv.runner_scope = 'case'
                OR (srv.runner_scope = 'general' AND srv.parent_run_id IS NULL)
              )
        """,
        (skill_id,),
    )
    pinned_sessions = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM chat_sessions WHERE pinned_skill_id = %s AND session_type = 'pinned_skill'",
        (skill_id,),
    )
    scheduled_tasks = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM scheduled_tasks WHERE skill_id = %s",
        (skill_id,),
    )
    listings = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM skill_market_listings WHERE skill_id = %s",
        (skill_id,),
    )
    replacement_refs = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM skills WHERE replaced_by_skill_id = %s",
        (skill_id,),
    )

    return {
        "active_install_count": (active_installs or {}).get("cnt", 0),
        "archived_install_count": (archived_installs or {}).get("cnt", 0),
        "historical_run_count": (historical_runs or {}).get("cnt", 0),
        "pinned_session_count": (pinned_sessions or {}).get("cnt", 0),
        "scheduled_task_count": (scheduled_tasks or {}).get("cnt", 0),
        "listing_count": (listings or {}).get("cnt", 0),
        "replacement_of_count": (replacement_refs or {}).get("cnt", 0),
    }


def get_lifecycle_impact(conn: Any, skill_id: str) -> dict:
    """Full lifecycle impact including can_archive/restore/delete."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError("skill not found")

    impact = compute_lifecycle_impact(conn, skill_id)
    status = skill.get("status", "draft")

    # Drafts can leave the active library without ever being published.
    can_archive = status in {"draft", "published"}
    # can_restore: only archived skills
    can_restore = status == "archived"
    # can_delete: draft or archived, and no dependencies
    can_delete, block_reasons = _can_delete(status, impact)
    policy = seed_policy(skill.get("skill_code"))
    if policy is not None:
        can_delete = False
        block_reasons.insert(0, "系统内置能力只能归档，不能删除")
        if policy.required:
            can_archive = False

    return {
        "skill_id": skill_id,
        "status": status,
        "replaced_by_skill_id": skill.get("replaced_by_skill_id"),
        "replaced_at": skill.get("replaced_at"),
        "replacement_reason": skill.get("replacement_reason"),
        **impact,
        "can_archive": can_archive,
        "archive_block_reasons": ["平台运行必需的系统内置能力不能归档"] if policy and policy.required else [],
        "can_restore": can_restore,
        "can_delete": can_delete,
        "delete_block_reasons": block_reasons,
    }


def _can_delete(status: str, impact: dict) -> tuple[bool, list[str]]:
    """Check if skill can be deleted. Returns (can_delete, block_reasons)."""
    reasons: list[str] = []
    if status not in ("draft", "archived"):
        reasons.append("must_archive_first")
    if impact.get("active_install_count", 0) > 0:
        reasons.append("active_install_exists")
    if impact.get("archived_install_count", 0) > 0:
        reasons.append("archived_install_exists")
    if impact.get("historical_run_count", 0) > 0:
        reasons.append("historical_run_exists")
    if impact.get("pinned_session_count", 0) > 0:
        reasons.append("pinned_session_exists")
    if impact.get("scheduled_task_count", 0) > 0:
        reasons.append("scheduled_task_exists")
    if impact.get("replacement_of_count", 0) > 0:
        reasons.append("replacement_target_exists")
    return len(reasons) == 0, reasons


# ─── Archive ─────────────────────────────────────────────────────


def archive_skill(
    conn: Any,
    skill_id: str,
    *,
    archived_by: str,
    reason: str = "",
    replaced_by_skill_id: str | None = None,
    replacement_reason: str | None = None,
    commit: bool = True,
    allow_draft: bool = True,
) -> dict:
    """Archive a draft or published skill. Returns skill + impact summary."""
    from app.services.chat_service import utc_now_iso

    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s FOR UPDATE", (skill_id,))
    if not skill:
        raise ValueError("skill not found")
    policy = seed_policy(skill.get("skill_code"))
    if policy and policy.required:
        raise ValueError("平台运行必需的系统内置能力不能归档")
    if skill.get("status") not in ({"published", "draft"} if allow_draft else {"published"}):
        raise ValueError("only published skills can be archived")

    replacement_id = str(replaced_by_skill_id or "").strip() or None
    if replacement_id:
        if replacement_id == skill_id:
            raise ValueError("replacement skill must differ")
        replacement = fetch_one(
            conn,
            "SELECT skill_id, status, replaced_by_skill_id FROM skills WHERE skill_id = %s",
            (replacement_id,),
        )
        if not replacement:
            raise ValueError("replacement skill not found")
        if str(replacement.get("status") or "") != "published":
            raise ValueError("replacement skill must be published")
        if str(replacement.get("replaced_by_skill_id") or "").strip() == skill_id:
            raise ValueError("replacement cycle is not allowed")

    now = utc_now_iso()
    replaced_at = now if replacement_id else None
    replacement_note = (
        (str(replacement_reason or "").strip() or str(reason or "").strip() or None)
        if replacement_id
        else None
    )

    # 1. Update skill status
    execute(
        conn,
        """UPDATE skills
           SET archived_from_status = status,
               status = 'archived',
               archived_at = %s,
               archived_by = %s,
               archived_reason = %s,
               replaced_by_skill_id = %s,
               replaced_at = %s,
               replacement_reason = %s,
               updated_at = %s,
               lifecycle_history_json = (COALESCE(lifecycle_history_json,'[]')::jsonb || %s::jsonb)::text
           WHERE skill_id = %s""",
        (now, archived_by, reason, replacement_id, replaced_at, replacement_note, now,
         json.dumps([dict(action='archive',actor=archived_by,at=now,from_status=skill['status'],reason=reason)]), skill_id),
    )

    # 2. Archive market listings
    listings_archived = execute(
        conn,
        """UPDATE skill_market_listings
           SET status = 'archived', updated_at = %s
           WHERE skill_id = %s AND status = 'published'""",
        (now, skill_id),
    )

    # 3. Pause scheduled tasks
    tasks_paused = execute(
        conn,
        """UPDATE scheduled_tasks
           SET is_active = false, next_run_at = NULL, updated_at = %s
           WHERE skill_id = %s AND is_active = true""",
        (now, skill_id),
    )

    if commit:
        conn.commit()

    impact = compute_lifecycle_impact(conn, skill_id)
    updated_skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))

    return {
        "skill": dict(updated_skill) if updated_skill else {},
        "impact": {
            **impact,
            "scheduled_tasks_paused": getattr(tasks_paused, "rowcount", 0) if hasattr(tasks_paused, "rowcount") else 0,
            "market_listings_archived": getattr(listings_archived, "rowcount", 0) if hasattr(listings_archived, "rowcount") else 0,
        },
    }


_LIFECYCLE_FIELDS = (
    "status", "archived_from_status", "archived_at", "archived_by", "archived_reason",
    "replaced_by_skill_id", "replaced_at", "replacement_reason", "updated_at",
)


def capture_lifecycle_state(conn: Any, skill_id: str) -> dict:
    """Snapshot only lifecycle data, locking it until the caller commits."""
    skill = fetch_one(conn, "SELECT " + ",".join(_LIFECYCLE_FIELDS) +
                      " FROM skills WHERE skill_id=%s FOR UPDATE", (skill_id,))
    if not skill:
        raise ValueError("skill not found")
    return {
        "skill": dict(skill),
        "listings": fetch_all(conn, "SELECT listing_id,status,updated_at FROM skill_market_listings "
                              "WHERE skill_id=%s AND status='published' FOR UPDATE", (skill_id,)),
        "tasks": fetch_all(conn, "SELECT task_id,is_active,next_run_at,updated_at FROM scheduled_tasks "
                           "WHERE skill_id=%s AND is_active IS TRUE FOR UPDATE", (skill_id,)),
    }


def _restore_lifecycle_state(conn: Any, skill_id: str, state: dict) -> None:
    skill = state["skill"]
    if skill.get("status") not in {"published", "draft"}:
        raise ValueError("invalid lifecycle restore state")
    execute(conn, "UPDATE skills SET " + ",".join(f"{key}=%s" for key in _LIFECYCLE_FIELDS) +
            " WHERE skill_id=%s", tuple(skill.get(key) for key in _LIFECYCLE_FIELDS) + (skill_id,))
    for row in state.get("listings", []):
        execute(conn, "UPDATE skill_market_listings SET status=%s,updated_at=%s "
                "WHERE listing_id=%s AND skill_id=%s", (row["status"], row["updated_at"], row["listing_id"], skill_id))
    for row in state.get("tasks", []):
        execute(conn, "UPDATE scheduled_tasks SET is_active=%s,next_run_at=%s,updated_at=%s "
                "WHERE task_id=%s AND skill_id=%s", (row["is_active"], row["next_run_at"], row["updated_at"], row["task_id"], skill_id))


# ─── Restore ─────────────────────────────────────────────────────


def restore_skill(conn: Any, skill_id: str, *, commit: bool = True, previous_state: dict | None = None, restored_by: str = 'system') -> dict:
    """Restore an archived skill to its previous draft or published state."""
    from app.services.chat_service import utc_now_iso

    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError("skill not found")
    if skill.get("status") != "archived":
        raise ValueError("only archived skills can be restored")
    # Mirrors ck_skills_execution_profile: only an explicit retired profile is barred.
    if skill.get("execution_profile") not in (None, "general_flexible"):
        raise ValueError("这项技能属于已停用的旧执行方式，不能恢复为可用；如需查看历史仍可在已归档中打开")
    if previous_state is not None:
        # A content activation journal captures exactly the rows archive_skill changes.
        # The deployment owner validates its provenance before calling this branch.
        _restore_lifecycle_state(conn, skill_id, previous_state)
        execute(conn, """UPDATE skills SET lifecycle_history_json =
            (COALESCE(lifecycle_history_json,'[]')::jsonb || %s::jsonb)::text WHERE skill_id=%s""",
            (json.dumps([dict(action='restore', actor=restored_by, at=utc_now_iso(),
                             to_status=previous_state['skill']['status'])]), skill_id))
        if commit:
            conn.commit()
        return dict(fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,)) or {})
    published_version = fetch_one(
        conn,
        "SELECT skill_version_id, input_schema_json FROM skill_versions WHERE skill_id = %s AND is_published = 1 LIMIT 1",
        (skill_id,),
    )
    if not published_version and skill.get('archived_from_status') != 'draft':
        raise ValueError("cannot restore skill without a published version")

    from app.services.patient_record_publish_service import has_encounter_input, assert_encounter_publish_ready
    if skill.get('archived_from_status') != 'draft' and published_version and has_encounter_input(published_version):
        assert_encounter_publish_ready(conn, published_version)

    now = utc_now_iso()
    execute(
        conn,
        """UPDATE skills
           SET status = CASE WHEN archived_from_status = 'draft' THEN 'draft' ELSE 'published' END,
               archived_at = NULL,
               archived_by = NULL,
               archived_reason = NULL,
               replaced_by_skill_id = NULL,
               replaced_at = NULL,
               replacement_reason = NULL,
               updated_at = %s,
               lifecycle_history_json = (COALESCE(lifecycle_history_json,'[]')::jsonb || %s::jsonb)::text
           WHERE skill_id = %s""",
        (now, json.dumps([dict(action='restore',actor=restored_by,at=now,to_status=skill.get('archived_from_status') or 'published')]), skill_id),
    )
    if commit:
        conn.commit()

    return dict(fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,)) or {})


# ─── Guarded Delete ──────────────────────────────────────────────


def guarded_delete_skill(conn: Any, skill_id: str, *, force: bool = False) -> dict:
    """Delete a skill. By default refuses if any dependency exists.
    With force=True (admin-only at the API layer) it pre-cleans dependencies,
    but publication audit records must always be retained."""
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s FOR UPDATE", (skill_id,))
    if not skill:
        raise ValueError("skill not found")

    if seed_policy(skill.get("skill_code")) is not None:
        return {
            "deleted": False,
            "error": "SKILL_DELETE_BUILTIN_FORBIDDEN",
            "message": "系统内置能力只能归档，不能删除",
        }

    # Lock the skill and its versions before checking audit references: even
    # an audit with no version cannot race the check and subsequent deletion.
    fetch_all(conn, "SELECT skill_version_id FROM skill_versions WHERE skill_id = %s FOR UPDATE", (skill_id,))
    published = fetch_one(conn, """SELECT 1 AS present FROM publish_attempt_audit a
        WHERE a.skill_id = %s OR a.skill_version_id IN
            (SELECT skill_version_id FROM skill_versions WHERE skill_id = %s)
        LIMIT 1""", (skill_id, skill_id))
    if published:
        return {
            "deleted": False,
            "error": "SKILL_DELETE_PUBLISH_AUDIT_RETAINED",
            "message": "该能力发布过，发布审计需保留，不能删除；可以改为归档。",
        }

    impact = compute_lifecycle_impact(conn, skill_id)

    if not force:
        can_delete, block_reasons = _can_delete(skill.get("status", "draft"), impact)

        if not can_delete:
            return {
                "deleted": False,
                "error": "SKILL_DELETE_BLOCKED",
                "delete_block_reasons": block_reasons,
                "impact": impact,
            }

        # Defensive check: scheduled_tasks (only in non-force; force handles below)
        task_count = fetch_one(
            conn,
            "SELECT COUNT(*) AS cnt FROM scheduled_tasks WHERE skill_id = %s",
            (skill_id,),
        )
        if (task_count or {}).get("cnt", 0) > 0:
            raise RuntimeError(f"defensive check failed: scheduled_tasks still exist for skill {skill_id}")
    else:
        # Force mode: clean every FK ref to skills.skill_id that delete_skill
        # doesn't already cover (PostgreSQL FKs are all ON DELETE NO ACTION).
        execute(
            conn,
            """UPDATE skills
               SET replaced_by_skill_id = NULL,
                   replaced_at = NULL,
                   replacement_reason = NULL
               WHERE replaced_by_skill_id = %s""",
            (skill_id,),
        )
        # chat_sessions.pinned_skill_id → NULL (preserve session, just unpin)
        execute(conn, "UPDATE chat_sessions SET pinned_skill_id = NULL WHERE pinned_skill_id = %s", (skill_id,))
        # NULL out (don't delete) skill_packages.materialized_skill_id
        execute(conn, "UPDATE skill_packages SET materialized_skill_id = NULL WHERE materialized_skill_id = %s", (skill_id,))
        # Remaining dependent rows are removed by the catalog-driven deletion below in foreign-key order.

    from app.services.skill_service import delete_skill
    delete_skill(conn, skill_id)
    conn.commit()

    return {"deleted": True, "force": force, "impact": impact if force else None}
