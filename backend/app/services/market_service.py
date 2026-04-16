from __future__ import annotations

import logging
import uuid
from typing import Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.skill_service import (
    _apply_skill_canonical_fields,
    _apply_skill_package_summary,
    resolve_preferred_entry_shell,
)

logger = logging.getLogger(__name__)

# Single-tenant user_id constant
_DEFAULT_USER = "system"


def _load_preferred_versions(conn, skill_ids: list[str]) -> dict[str, dict]:
    if not skill_ids:
        return {}
    rows = fetch_all(
        conn,
        """
        WITH ranked AS (
            SELECT skill_id, runtime_mode, runtime_adapter, output_object_types_json,
                   launch_contract_json, reasoning_schema_json, is_published,
                   package_id, entry_shell_policy,
                   ROW_NUMBER() OVER (PARTITION BY skill_id ORDER BY created_at DESC) AS rn_latest,
                   ROW_NUMBER() OVER (PARTITION BY skill_id, is_published ORDER BY created_at DESC) AS rn_pub
            FROM skill_versions
            WHERE skill_id = ANY(%s)
        )
        SELECT skill_id, runtime_mode, runtime_adapter, output_object_types_json,
               launch_contract_json, reasoning_schema_json, is_published, rn_latest, rn_pub,
               package_id, entry_shell_policy
        FROM ranked
        WHERE rn_latest = 1 OR (is_published = 1 AND rn_pub = 1)
        """,
        (skill_ids,),
    )
    version_map: dict[str, dict] = {}
    for row in rows:
        sid = row["skill_id"]
        if sid not in version_map or (row["is_published"] and row["rn_pub"] == 1):
            version_map[sid] = row
    return version_map


def _load_package_summaries(conn, package_ids: list[str]) -> dict[str, dict]:
    keys = [str(package_id or "").strip() for package_id in package_ids if str(package_id or "").strip()]
    if not keys:
        return {}
    rows = fetch_all(
        conn,
        """
        SELECT package_id, source_type, source_ref, source_repo, source_path,
               source_branch, import_status, pack_format
        FROM skill_packages
        WHERE package_id = ANY(%s)
        """,
        (keys,),
    )
    return {
        str(row.get("package_id")): {
            "package_id": row.get("package_id"),
            "package_source_type": row.get("source_type"),
            "package_source_ref": row.get("source_ref"),
            "package_source_repo": row.get("source_repo"),
            "package_source_path": row.get("source_path"),
            "package_source_branch": row.get("source_branch"),
            "package_import_status": row.get("import_status"),
            "package_pack_format": row.get("pack_format"),
        }
        for row in rows
        if row.get("package_id")
    }


def _attach_package_summary(version: dict | None, package_map: dict[str, dict]) -> dict | None:
    if not version:
        return version
    package_id = str(version.get("package_id") or "").strip()
    if not package_id:
        return version
    return {
        **version,
        **package_map.get(
            package_id,
            {
                "package_id": package_id,
                "package_source_type": None,
                "package_source_ref": None,
                "package_source_repo": None,
                "package_source_path": None,
                "package_source_branch": None,
                "package_import_status": None,
                "package_pack_format": None,
            },
        ),
    }


def _build_installed_version(row: dict) -> dict | None:
    installed_version_id = row.get("installed_version_id")
    if not installed_version_id:
        return None
    return {
        "skill_version_id": installed_version_id,
        "skill_id": row.get("installed_skill_id"),
        "runtime_mode": row.get("version_runtime_mode"),
        "runtime_adapter": row.get("version_runtime_adapter"),
        "output_object_types_json": row.get("version_output_object_types_json"),
        "launch_contract_json": row.get("version_launch_contract_json"),
        "reasoning_schema_json": row.get("version_reasoning_schema_json"),
        "entry_shell_policy": row.get("version_entry_shell_policy"),
        "package_id": row.get("version_package_id"),
        "package_source_type": row.get("package_source_type"),
        "package_source_ref": row.get("package_source_ref"),
        "package_source_repo": row.get("package_source_repo"),
        "package_source_path": row.get("package_source_path"),
        "package_source_branch": row.get("package_source_branch"),
        "package_import_status": row.get("package_import_status"),
        "package_pack_format": row.get("package_pack_format"),
    }


# ─── Listing CRUD ────────────────────────────────────────────────────


def create_listing(conn, payload: dict) -> dict:
    """Create a new market listing (status=draft). Validates that skill_id exists.

    External GitHub listings must be created via import_skill_from_github().
    """
    # Block direct creation of github listings
    if payload.get("source_type") == "github":
        raise ValueError("外部导入 listing 必须通过 POST /market/import-from-github 创建")

    skill = fetch_one(conn, "SELECT skill_id, skill_name FROM skills WHERE skill_id = %s", (payload["skill_id"],))
    if not skill:
        raise ValueError(f"skill not found: {payload['skill_id']}")

    version = None
    version_id = payload.get("version_id")
    if version_id:
        version = fetch_one(
            conn,
            "SELECT runtime_mode FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
            (payload["skill_id"], version_id),
        )
    else:
        version = fetch_one(
            conn,
            """
            SELECT runtime_mode
            FROM skill_versions
            WHERE skill_id = %s AND is_published = 1
            ORDER BY created_at DESC, skill_version_id DESC
            LIMIT 1
            """,
            (payload["skill_id"],),
        )
    if version and (version.get("runtime_mode") or "default") == "workflow":
        raise ValueError("WORKFLOW_SKILL_CANNOT_BE_LISTED")

    now = utc_now_iso()
    listing_id = str(uuid.uuid4())
    tags_json = dumps_json(payload.get("tags", []))

    try:
        execute(
            conn,
            """INSERT INTO skill_market_listings
               (listing_id, skill_id, version_id, publisher_id, source_type,
                source_repo, source_path, source_ref,
                status, trust_level, display_name, display_description, tags,
                install_count, extra_meta_json, created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s)""",
            (
                listing_id,
                payload["skill_id"],
                payload.get("version_id"),
                "system",
                payload.get("source_type", "local"),
                payload.get("source_repo"),
                payload.get("source_path"),
                payload.get("source_ref"),
                "draft",
                payload.get("trust_level", "untrusted"),
                payload.get("display_name") or skill["skill_name"],
                payload.get("display_description"),
                tags_json,
                payload.get("extra_meta_json"),
                now,
                now,
            ),
        )
    except Exception as exc:
        is_unique = False
        try:
            import psycopg.errors
            is_unique = isinstance(exc, psycopg.errors.UniqueViolation)
        except Exception:
            pass
        if not is_unique:
            is_unique = "unique" in str(exc).lower()
        if is_unique:
            raise ValueError("github source already imported") from exc
        raise
    return {"listing_id": listing_id}


def update_listing(conn, listing_id: str, payload: dict) -> dict:
    """Patch listing fields. Blocks protected fields for github listings."""
    existing = fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (listing_id,))
    if not existing:
        raise ValueError(f"listing not found: {listing_id}")

    # For github-sourced listings, block modification of protected fields
    if existing.get("source_type") == "github":
        blocked_fields = {
            "status", "version_id", "latest_imported_version_id",
            "compatibility_status", "compatibility_report_json",
            "source_type", "source_repo", "source_path",
        }
        requested_blocked = set(payload.keys()) & blocked_fields
        if requested_blocked:
            raise ValueError(
                f"外部导入 listing 不允许直接修改以下字段: {', '.join(sorted(requested_blocked))}。"
                "请使用 publish/unpublish/refresh API。"
            )

    sets: list[str] = []
    params: list = []

    for field in ("display_name", "display_description", "trust_level", "version_id", "status", "extra_meta_json"):
        val = payload.get(field)
        if val is not None:
            sets.append(f"{field} = %s")
            params.append(val)

    if "tags" in payload and payload["tags"] is not None:
        sets.append("tags = %s")
        params.append(dumps_json(payload["tags"]))

    # Set published_at on first publish
    new_status = payload.get("status")
    if new_status == "published" and existing.get("status") != "published":
        sets.append("published_at = %s")
        params.append(utc_now_iso())

    if not sets:
        return existing

    sets.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(listing_id)

    execute(conn, f"UPDATE skill_market_listings SET {', '.join(sets)} WHERE listing_id = %s", tuple(params))

    return fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (listing_id,))


def list_listings(
    conn,
    *,
    status: Optional[str] = None,
    tag: Optional[str] = None,
    keyword: Optional[str] = None,
    include_all: bool = False,
) -> list[dict]:
    """List listings with optional filters. include_all=False returns only published."""
    query = """
        SELECT l.*, s.skill_name, s.skill_code, s.skill_category,
               s.execution_profile, s.skill_scope, s.capability_type,
               s.skill_kind, s.domain_engine, s.capability_family,
               s.domain_profile_json, s.default_launch_contract_json
        FROM skill_market_listings l
        JOIN skills s ON s.skill_id = l.skill_id
        WHERE 1=1
    """
    params: list = []

    if not include_all:
        query += " AND l.status = 'published'"
    elif status:
        query += " AND l.status = %s"
        params.append(status)

    if keyword:
        query += " AND (l.display_name ILIKE %s OR l.display_description ILIKE %s OR s.skill_name ILIKE %s)"
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        params.extend([like, like, like])

    if tag:
        # Exact tag match via jsonb containment (not substring ILIKE)
        query += " AND l.tags::jsonb @> %s::jsonb"
        params.append(dumps_json([tag]))

    query += " ORDER BY l.install_count DESC, l.created_at DESC"
    rows = fetch_all(conn, query, tuple(params))
    version_map = _load_preferred_versions(
        conn,
        [row["skill_id"] for row in rows if row.get("skill_id")],
    )
    package_map = _load_package_summaries(
        conn,
        [version.get("package_id") for version in version_map.values() if version.get("package_id")],
    )

    from app.services.launch_contract_service import infer_launch_contract

    for row in rows:
        row["tags"] = loads_json(row.get("tags"), [])
        row["extra_meta"] = loads_json(row.get("extra_meta_json"), {})
        version = _attach_package_summary(version_map.get(row.get("skill_id")), package_map)
        enriched = _apply_skill_canonical_fields(row, version=version)
        row.update(enriched)
        row.update(_apply_skill_package_summary(row, version=version))
        row["launch_contract"] = infer_launch_contract(skill=row, version=version)
        row["entry_shell_policy"] = (version or {}).get("entry_shell_policy") or "auto"
        row["preferred_entry_shell"] = resolve_preferred_entry_shell(
            row,
            version,
            launch_contract=row["launch_contract"],
        )
    return rows


def get_listing(conn, listing_id: str) -> Optional[dict]:
    """Get a single listing with skill info."""
    row = fetch_one(
        conn,
        """SELECT l.*, s.skill_name, s.skill_code, s.skill_category,
                  s.execution_profile, s.skill_scope, s.capability_type,
                  s.skill_kind, s.domain_engine, s.capability_family,
                  s.domain_profile_json, s.default_launch_contract_json
           FROM skill_market_listings l
           JOIN skills s ON s.skill_id = l.skill_id
           WHERE l.listing_id = %s""",
        (listing_id,),
    )
    if row:
        row["tags"] = loads_json(row.get("tags"), [])
        row["extra_meta"] = loads_json(row.get("extra_meta_json"), {})
        version_map = _load_preferred_versions(conn, [row["skill_id"]])
        package_map = _load_package_summaries(
            conn,
            [version.get("package_id") for version in version_map.values() if version.get("package_id")],
        )
        version = _attach_package_summary(version_map.get(row["skill_id"]), package_map)
        enriched = _apply_skill_canonical_fields(row, version=version)
        row.update(enriched)
        row.update(_apply_skill_package_summary(row, version=version))
        from app.services.launch_contract_service import infer_launch_contract

        row["launch_contract"] = infer_launch_contract(skill=row, version=version)
        row["entry_shell_policy"] = (version or {}).get("entry_shell_policy") or "auto"
        row["preferred_entry_shell"] = resolve_preferred_entry_shell(
            row,
            version,
            launch_contract=row["launch_contract"],
        )
    return row


# ─── Install / Uninstall ─────────────────────────────────────────────


def install_skill(
    conn,
    listing_id: str,
    *,
    user_id: str = _DEFAULT_USER,
    pin_version: bool = False,
    version_id: Optional[str] = None,
) -> dict:
    """Idempotent, concurrency-safe install with re-activation support.

    Supports version_id specification and caller identity.
    """
    # Verify listing exists and is published
    listing = fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (listing_id,))
    if not listing:
        raise ValueError(f"listing not found: {listing_id}")
    if listing["status"] != "published":
        raise ValueError("can only install published listings")
    skill_id = listing["skill_id"]
    skill = fetch_one(conn, "SELECT status FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError(f"skill not found: {skill_id}")
    if skill.get("status") != "published":
        raise ValueError("can only install published skills")

    # Determine effective version_id
    effective_version_id = version_id or listing.get("version_id")
    if not effective_version_id:
        raise ValueError("no published version available for install")

    # Force pinning when caller explicitly specifies a version
    if version_id:
        pin_version = True

    # Validate the version
    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_version_id = %s",
        (effective_version_id,),
    )
    if not version:
        raise ValueError(f"version not found: {effective_version_id}")
    if version["skill_id"] != skill_id:
        raise ValueError("version does not belong to this listing's skill")
    if not version.get("is_published"):
        raise ValueError("can only install published versions")

    # Provenance check (only for github-sourced listings)
    if listing.get("source_type") == "github":
        if version.get("origin_listing_id") != listing_id:
            raise ValueError("version was not created by this listing (origin_listing_id mismatch)")

    # Compatibility check
    if version.get("compatibility_status") == "incompatible":
        raise ValueError("cannot install incompatible version")

    # Bundle readiness
    if version.get("bundle_status") is not None and version.get("bundle_status") != "ready":
        raise ValueError(f"bundle version not ready: {version.get('bundle_status')}")

    # Deep agent readiness
    if (version.get("runtime_mode") or "default") == "deep_agent":
        if version.get("runtime_status") != "ready":
            raise ValueError(f"deep_agent version not ready: {version.get('runtime_status')}")

    # Pre-check: skill-level uniqueness (same user, same skill)
    existing_install = fetch_one(
        conn,
        """SELECT install_id, listing_id FROM skill_installs
           WHERE user_id = %s AND installed_skill_id = %s AND status = 'active'""",
        (user_id, skill_id),
    )
    if existing_install:
        if existing_install["listing_id"] == listing_id:
            # Same listing — upsert path (re-activate or update version)
            pass
        else:
            raise ValueError(
                f"该技能已通过其他来源安装 (listing_id={existing_install['listing_id']})，"
                "请先卸载再安装新来源"
            )

    now = utc_now_iso()
    install_id = str(uuid.uuid4())

    # Atomic upsert
    try:
        upserted = fetch_one(
            conn,
            """INSERT INTO skill_installs
               (install_id, user_id, listing_id, installed_skill_id,
                installed_version_id, pin_version, status, installed_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, 'active', %s, %s)
               ON CONFLICT ON CONSTRAINT uq_installs_user_listing
               DO UPDATE SET status = 'active',
                             installed_skill_id = EXCLUDED.installed_skill_id,
                             installed_version_id = EXCLUDED.installed_version_id,
                             pin_version = EXCLUDED.pin_version,
                             updated_at = EXCLUDED.updated_at
               WHERE skill_installs.status <> 'active'
               RETURNING *""",
            (
                install_id, user_id, listing_id, skill_id,
                effective_version_id, pin_version, now, now,
            ),
        )
    except Exception as exc:
        # Catch UniqueViolation on uq_installs_user_skill (concurrent install of same skill via different listing)
        is_unique = False
        try:
            import psycopg.errors
            is_unique = isinstance(exc, psycopg.errors.UniqueViolation)
        except Exception:
            pass
        if not is_unique:
            is_unique = "unique" in str(exc).lower()
        if is_unique and "uq_installs_user_skill" in str(exc):
            raise ValueError("该技能已通过其他来源安装，请先卸载再安装新来源") from exc
        raise

    if upserted:
        is_new_insert = upserted.get("install_id") == install_id
        was_reactivated = (not is_new_insert
                           and not (existing_install and existing_install["listing_id"] == listing_id))
        # Increment for new installs and reactivations (uninstall decrements)
        if is_new_insert or was_reactivated:
            execute(
                conn,
                "UPDATE skill_market_listings SET install_count = install_count + 1 WHERE listing_id = %s",
                (listing_id,),
            )
        return upserted

    # Should not reach here since ON CONFLICT always returns, but defensive fallback
    actual = fetch_one(
        conn,
        "SELECT * FROM skill_installs WHERE user_id = %s AND listing_id = %s",
        (user_id, listing_id),
    )
    if not actual:
        raise ValueError("install upsert failed: install record missing after conflict no-op")
    return actual


def switch_version(
    conn,
    install_id: str,
    version_id: str,
    *,
    user_id: str = _DEFAULT_USER,
) -> dict:
    """Switch installed skill to a different version.

    Validates ownership, provenance, compatibility, and readiness.
    """
    install = fetch_one(
        conn,
        "SELECT * FROM skill_installs WHERE install_id = %s",
        (install_id,),
    )
    if not install:
        raise ValueError(f"install not found: {install_id}")
    if install["user_id"] != user_id:
        raise ValueError("install does not belong to this user")

    skill_id = install["installed_skill_id"]
    listing_id = install["listing_id"]

    # Validate version
    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_version_id = %s",
        (version_id,),
    )
    if not version:
        raise ValueError(f"version not found: {version_id}")
    if version["skill_id"] != skill_id:
        raise ValueError("version does not belong to this skill")

    # Reject true draft versions (never published and not from an import)
    if not version.get("is_published") and not version.get("origin_listing_id"):
        raise ValueError("cannot switch to a draft version that has never been published")

    # Provenance check (only for github-sourced listings)
    listing = fetch_one(
        conn,
        "SELECT source_type FROM skill_market_listings WHERE listing_id = %s",
        (listing_id,),
    )
    if listing and listing.get("source_type") == "github":
        if version.get("origin_listing_id") != listing_id:
            raise ValueError("version was not created by this listing (origin_listing_id mismatch)")

    # Compatibility
    if version.get("compatibility_status") == "incompatible":
        raise ValueError("cannot switch to incompatible version")

    # Bundle readiness
    if version.get("bundle_status") is not None and version.get("bundle_status") != "ready":
        raise ValueError(f"bundle version not ready: {version.get('bundle_status')}")

    # Deep agent readiness
    if (version.get("runtime_mode") or "default") == "deep_agent":
        if version.get("runtime_status") != "ready":
            raise ValueError(f"deep_agent version not ready: {version.get('runtime_status')}")

    now = utc_now_iso()
    execute(
        conn,
        """UPDATE skill_installs
           SET installed_version_id = %s, pin_version = true, updated_at = %s
           WHERE install_id = %s""",
        (version_id, now, install_id),
    )

    return fetch_one(
        conn,
        "SELECT * FROM skill_installs WHERE install_id = %s",
        (install_id,),
    )


def uninstall_skill(conn, install_id: str, *, user_id: Optional[str] = None) -> dict:
    """Soft delete: set status to archived, decrement install_count."""
    existing = fetch_one(conn, "SELECT * FROM skill_installs WHERE install_id = %s", (install_id,))
    if not existing:
        raise ValueError(f"install not found: {install_id}")

    # Ownership check if user_id provided
    if user_id and existing["user_id"] != user_id:
        raise ValueError("install does not belong to this user")

    if existing["status"] == "archived":
        return {"install_id": install_id, "status": "archived"}

    now = utc_now_iso()
    execute(
        conn,
        "UPDATE skill_installs SET status = 'archived', updated_at = %s WHERE install_id = %s",
        (now, install_id),
    )
    # Decrement install_count (floor at 0)
    execute(
        conn,
        """UPDATE skill_market_listings
           SET install_count = GREATEST(install_count - 1, 0)
           WHERE listing_id = %s""",
        (existing["listing_id"],),
    )
    return {"install_id": install_id, "status": "archived"}


def list_installs(conn, user_id: str, *, status: Optional[str] = None) -> list[dict]:
    """List installs for a user, joined with listing, skill, and version info."""
    query = """
        SELECT i.*, l.display_name, l.display_description, l.trust_level, l.tags,
               s.skill_name, s.skill_code, s.skill_category, s.execution_profile,
               s.skill_scope, s.capability_type,
               s.skill_kind, s.domain_engine, s.capability_family,
               s.domain_profile_json, s.default_launch_contract_json,
               sv.source_ref AS version_source_ref,
               sv.package_id AS version_package_id,
               sv.runtime_mode AS version_runtime_mode,
               sv.runtime_adapter AS version_runtime_adapter,
               sv.runtime_status AS version_runtime_status,
               sv.compatibility_status AS version_compatibility_status,
               sv.pack_format AS version_pack_format,
               sv.entry_shell_policy AS version_entry_shell_policy,
               sv.output_object_types_json AS version_output_object_types_json,
               sv.launch_contract_json AS version_launch_contract_json,
               sv.reasoning_schema_json AS version_reasoning_schema_json,
               p.source_type AS package_source_type,
               p.source_ref AS package_source_ref,
               p.source_repo AS package_source_repo,
               p.source_path AS package_source_path,
               p.source_branch AS package_source_branch,
               p.import_status AS package_import_status,
               p.pack_format AS package_pack_format
        , s.status AS skill_status
        FROM skill_installs i
        JOIN skill_market_listings l ON l.listing_id = i.listing_id
        JOIN skills s ON s.skill_id = i.installed_skill_id
        LEFT JOIN skill_versions sv ON sv.skill_version_id = i.installed_version_id
        LEFT JOIN skill_packages p ON p.package_id = sv.package_id
        WHERE i.user_id = %s
    """
    params: list = [user_id]

    if status:
        query += " AND i.status = %s"
        params.append(status)
    else:
        query += " AND i.status = 'active'"

    query += " ORDER BY i.installed_at DESC"
    rows = fetch_all(conn, query, tuple(params))

    from app.services.launch_contract_service import infer_launch_contract

    for row in rows:
        row["tags"] = loads_json(row.get("tags"), [])
        installed_version = _build_installed_version(row)
        enriched = _apply_skill_canonical_fields(row, version=installed_version)
        row.update(enriched)
        row.update(_apply_skill_package_summary(row, version=installed_version))
        row["launch_contract"] = infer_launch_contract(
            skill=row,
            version=installed_version,
        )
        row["entry_shell_policy"] = (installed_version or {}).get("entry_shell_policy") or "auto"
        row["preferred_entry_shell"] = resolve_preferred_entry_shell(
            row,
            installed_version,
            launch_contract=row["launch_contract"],
        )
    return rows
