#!/usr/bin/env python3
"""Read-only audit of what `import_runtime_seed.py --replace-runtime` would replace.

Before a hospital operator runs the destructive `--replace-runtime` import, this
script explains:
  - which tables the import will TRUNCATE (TABLE_ORDER minus users),
  - which OTHER tables `TRUNCATE ... CASCADE` will pull in via foreign keys
    (e.g. external_skill_runs call history referencing external_skill_exposures),
  - whether the target DB already contains hospital-production data.

The CASCADE blast radius is computed STATICALLY from the live FK graph
(pg_constraint); this script never executes TRUNCATE, not even inside a
rolled-back transaction.

HARD RULES:
  - Strictly read-only: the connection is forced read-only and every statement
    is a SELECT against user tables / catalogs.
  - The report must not contain secrets: only table names, row counts and a
    password-masked DSN are emitted (user_ids are never listed, only counted).

Outcome contract (consumed by the import-seed wrapper):
  - ok            = the audit itself completed (hard failures only -> false).
  - requires_manual_confirmation + confirmation_required[{table, rows, reason}]
                  = live-DB findings that need human sign-off (NOT failures).
  - exit code 0   = audit completed, even when sign-off is required; 1 = hard
    failure (abort).

Usage:
    python3 scripts/audit_runtime_seed_replace_scope.py \
        --package deploy-seed/runtime-seed-xxx.tar.gz \
        --pg-dsn "$PG_DSN" \
        --output replace-scope-audit.json

Runs both on a dev machine (PYTHONPATH=backend + backend/.venv) and inside the
backend container (scripts copied next to a `backend -> /app` symlink, same
convention as hospital-offline-import-seed.sh).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import runtime_seed_lib  # noqa: E402

# Report schema: still v1 (not frozen until release). 2026-06 revision within
# v1: `blockers` now carries only hard audit failures (package corrupt /
# parse failure / unknown schema); "live DB needs human sign-off" items moved
# to the machine-readable top-level `confirmation_required` array (each item
# {table, rows, reason}) plus the `requires_manual_confirmation` bool, and
# `ok` now means "the audit itself completed successfully" - a live hospital
# DB audits to ok=true + requires_manual_confirmation=true, so downstream
# import-seed can distinguish "abort" from "wait for sign-off".
REPORT_SCHEMA_VERSION = "runtime-seed-replace-scope-audit/v1"

# Classification of every runtime_seed_lib.TABLE_ORDER table. Rationales are
# grounded in the export filters of runtime_seed_lib._load_runtime_rows and in
# how each table is populated at the hospital.
#   platform_builtin        -> populated by platform delivery / app startup
#                              backfills; non-empty is NOT evidence of hospital
#                              data.
#   mixed                   -> seeded by delivery AND writable by hospital
#                              operations; non-empty counts as hospital data.
#   hospital_production     -> written only by hospital production usage.
#   unknown_requires_review -> not covered by this map (new table in
#                              TABLE_ORDER); requires a human decision.
DATA_CLASSIFICATION: dict[str, dict[str, str]] = {
    "departments": {
        "classification": "platform_builtin",
        "rationale": (
            "Exported in full as the org baseline for skill/department wiring; "
            "treated as platform-managed by the delivery contract. If the hospital "
            "added departments locally they would be lost on replace - compare "
            "seed vs DB row counts before confirming."
        ),
    },
    "users": {
        "classification": "mixed",
        "rationale": (
            "Seed exports only admin users, external facade users "
            "(user_id LIKE 'external_facade:%') and exposure creators "
            "(runtime_seed_lib._load_runtime_rows) - these are platform "
            "delivery artifacts, and bootstrap.py:1956 (ensure_seed_data) "
            "always creates the 'admin' account on first startup. Hospitals "
            "create their own operator accounts in production, so the "
            "hospital-data assessment uses a seed-MEMBERSHIP judgement "
            "instead of a raw row count: users counts as hospital data only "
            "if the DB contains user_ids beyond (seed users + 'admin'). A "
            "fresh install must yield has_hospital_data=false. users is "
            "EXCLUDED from the --replace-runtime TRUNCATE list either way."
        ),
    },
    "files": {
        "classification": "mixed",
        "rationale": (
            "Seed exports only files referenced by kb_documents / "
            "rule_asset_sources / skill_versions.skill_md_file_id. Hospital "
            "uploads (case PDFs, chat attachments) live in the same table and "
            "WOULD be truncated by --replace-runtime."
        ),
    },
    "system_settings": {
        "classification": "platform_builtin",
        "rationale": (
            "Full-table export; rows are also (re)written by app startup "
            "backfills in database_pg.py (_seed_default_pdf_parse_strategy_setting, "
            "_ensure_sandbox_desired_packages_include_defaults, "
            "_backfill_general_entry_shell_policies), so non-empty does NOT "
            "indicate hospital data and this table is excluded from the "
            "has_hospital_data judgement. Caveat: settings edited in the "
            "hospital admin UI are still lost on replace."
        ),
    },
    "skills": {
        "classification": "platform_builtin",
        "rationale": (
            "Method/skill definitions are authored on the middle machine; the "
            "export takes all non-archived skills. Hospitals consume skills, "
            "they do not author them in the offline delivery model."
        ),
    },
    "skill_packages": {
        "classification": "platform_builtin",
        "rationale": (
            "Package metadata for delivered skill versions (only packages "
            "referenced by exported skill_versions.package_id)."
        ),
    },
    "skill_versions": {
        "classification": "platform_builtin",
        "rationale": (
            "Published skill versions (plus versions referenced by listings / "
            "installs / external exposures) delivered by the platform."
        ),
    },
    "skill_market_listings": {
        "classification": "platform_builtin",
        "rationale": (
            "Marketplace listing state created by platform delivery flows for "
            "the delivered skills."
        ),
    },
    "skill_installs": {
        "classification": "platform_builtin",
        "rationale": (
            "Install state rows tied to delivered listings; recreated by the "
            "seed import."
        ),
    },
    "skill_version_external_interfaces": {
        "classification": "platform_builtin",
        "rationale": (
            "External interface contracts generated for published skill "
            "versions; derived data shipped with the seed."
        ),
    },
    "external_tenants": {
        "classification": "mixed",
        "rationale": (
            "Initial tenants are delivered by the seed, but hospital "
            "integration teams may create additional tenants post-install."
        ),
    },
    "external_api_keys": {
        "classification": "mixed",
        "rationale": (
            "Seed may carry key hashes (external_key_mode=preserve_hash), but "
            "hospitals rotate/issue API keys in production; truncation "
            "invalidates locally issued credentials."
        ),
    },
    "external_skill_exposures": {
        "classification": "mixed",
        "rationale": (
            "Seeded exposures plus hospital-created exposures share this table. "
            "NOTE: external_skill_runs (external call history) FK-references "
            "exposure_id, so TRUNCATE CASCADE on this table wipes call history "
            "- see cascade_affected_tables."
        ),
    },
    "llm_provider": {
        "classification": "platform_builtin",
        "rationale": (
            "Provider registry delivered by the platform (llm_key_mode=skeleton "
            "ships disabled providers without keys). CAUTION: API keys "
            "re-entered at the hospital live in these rows and are lost on "
            "replace - they must be re-entered afterwards."
        ),
    },
    "llm_model_registry": {
        "classification": "platform_builtin",
        "rationale": "Model registry rows managed by platform delivery.",
    },
    "llm_task_routing": {
        "classification": "platform_builtin",
        "rationale": "Task-to-model routing rows managed by platform delivery.",
    },
    "llm_config_version": {
        "classification": "platform_builtin",
        "rationale": "LLM config version singleton managed by platform delivery.",
    },
    "rule_collections": {
        "classification": "platform_builtin",
        "rationale": (
            "Compiled rule collections from the method distillation pipeline; "
            "not authored at the hospital."
        ),
    },
    "rule_assets": {
        "classification": "platform_builtin",
        "rationale": (
            "Compiled rule assets from the method distillation pipeline; not "
            "authored at the hospital."
        ),
    },
    "kb_documents": {
        "classification": "mixed",
        "rationale": (
            "Seed ships system-scope KB documents (visibility_scope / kb_tier / "
            "owner_user_id = 'system' filters in _load_runtime_rows); hospital "
            "user-uploaded KB documents share this table and would be truncated."
        ),
    },
    "rule_asset_sources": {
        "classification": "platform_builtin",
        "rationale": (
            "Provenance links between compiled rules and their source files/KB "
            "docs; derived platform data."
        ),
    },
    "skill_kb_bindings": {
        "classification": "platform_builtin",
        "rationale": (
            "Bindings between delivered skills and seeded system KB docs "
            "(exported only for seeded skills/docs)."
        ),
    },
}

# Tables whose classification participates in the has_hospital_data judgement.
_HOSPITAL_DATA_CLASSES = {"hospital_production", "mixed", "unknown_requires_review"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _mask_dsn(dsn: str) -> str:
    """Mask any password embedded in a DSN before it may enter the report."""
    masked = re.sub(r"://([^:/@]+):([^@]*)@", r"://\1:***@", dsn)
    masked = re.sub(r"(password\s*=\s*)[^\s]+", r"\1***", masked, flags=re.IGNORECASE)
    return masked


def _non_seed_user_ids(db_user_ids: set[str], seed_user_ids: set[str]) -> set[str]:
    """user_ids present in the DB that the platform delivery does NOT explain.

    Mirrors the export filter semantics of runtime_seed_lib._load_runtime_rows:
    the seed's users rows are exactly the platform delivery artifacts (admin
    role users, 'external_facade:%' facade users, exposure creators). On top
    of that, bootstrap.py:1956 (ensure_seed_data) always creates the 'admin'
    account on the first startup of an empty DB, so 'admin' is expected even
    when it is absent from the seed package. Anything beyond that union was
    created at the hospital and counts as hospital data. Purpose: a fresh
    install (no business data) must audit to has_hospital_data=false.
    """
    return set(db_user_ids) - (set(seed_user_ids) | {"admin"})


def _connect_read_only(dsn: str):
    import psycopg
    from psycopg.rows import dict_row

    conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True)
    # Defense in depth: force the session read-only so even an accidental
    # write statement would be rejected by PostgreSQL.
    # NOTE: `conn.read_only = True` would be a no-op here - psycopg3 only
    # applies connection characteristics when it sends a BEGIN, and in
    # autocommit mode no BEGIN is ever issued. Set the session default
    # explicitly instead (keeps autocommit; every implicit transaction is
    # then READ ONLY).
    conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    return conn


def _existing_tables(conn, tables: list[str]) -> set[str]:
    existing: set[str] = set()
    for table in tables:
        row = conn.execute("SELECT to_regclass(%s) AS name", (f"public.{table}",)).fetchone()
        if row and row.get("name"):
            existing.add(table)
    return existing


def _row_count(conn, table: str) -> int:
    quoted = runtime_seed_lib._quote_ident(table)
    row = conn.execute(f"SELECT count(*) AS n FROM {quoted}").fetchone()  # noqa: S608 - ident quoted
    return int(row["n"]) if row else 0


def _fk_edges(conn) -> list[dict[str, str]]:
    """All FK edges between public tables: referencing -> referenced."""
    rows = conn.execute(
        """
        SELECT con.conname AS constraint_name,
               rel.relname AS referencing_table,
               frel.relname AS referenced_table
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        JOIN pg_class frel ON frel.oid = con.confrelid
        JOIN pg_namespace fnsp ON fnsp.oid = frel.relnamespace
        WHERE con.contype = 'f'
          AND nsp.nspname = 'public'
          AND fnsp.nspname = 'public'
        ORDER BY frel.relname, rel.relname, con.conname
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _cascade_closure(edges: list[dict[str, str]], roots: set[str]) -> set[str]:
    """TRUNCATE ... CASCADE closure: every table FK-referencing an affected
    table is itself truncated, recursively (PostgreSQL semantics)."""
    children_by_parent: dict[str, set[str]] = {}
    for edge in edges:
        children_by_parent.setdefault(edge["referenced_table"], set()).add(edge["referencing_table"])
    affected = set(roots)
    frontier = list(roots)
    while frontier:
        parent = frontier.pop()
        for child in children_by_parent.get(parent, set()):
            if child not in affected:
                affected.add(child)
                frontier.append(child)
    return affected


def build_report(*, package: Path, pg_dsn: str) -> dict:
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []

    # --- seed package -------------------------------------------------------
    if package.is_dir():
        seed_json = package / "runtime_seed.json"
        seed_package_sha256 = runtime_seed_lib._sha256_file(seed_json) if seed_json.exists() else None
        warnings.append(
            "package is a directory; seed_package_sha256 is the SHA256 of runtime_seed.json only"
        )
    else:
        seed_package_sha256 = runtime_seed_lib._sha256_file(package)

    manifest, _root, tmp = runtime_seed_lib._load_package(package)
    try:
        manifest_schema = manifest.get("schema_version")
        if manifest_schema != runtime_seed_lib.PACKAGE_SCHEMA_VERSION:
            blockers.append(
                f"seed package schema_version={manifest_schema!r} does not match "
                f"expected {runtime_seed_lib.PACKAGE_SCHEMA_VERSION!r}"
            )
        manifest_tables = manifest.get("tables") or {}
        seed_tables = {
            table: len(manifest_tables.get(table) or [])
            for table in runtime_seed_lib.TABLE_ORDER
        }
        for table in sorted(set(manifest_tables) - set(runtime_seed_lib.TABLE_ORDER)):
            warnings.append(f"seed package contains table outside TABLE_ORDER: {table}")
            seed_tables[table] = len(manifest_tables.get(table) or [])
        # user_ids shipped by the platform delivery, for the users
        # seed-membership judgement (see _non_seed_user_ids).
        seed_user_ids = {
            str(row["user_id"])
            for row in (manifest_tables.get("users") or [])
            if isinstance(row, dict) and row.get("user_id")
        }
    finally:
        if tmp:
            tmp.cleanup()

    # --- target database (read-only) ----------------------------------------
    with _connect_read_only(pg_dsn) as conn:
        existing = _existing_tables(conn, runtime_seed_lib.TABLE_ORDER)
        target_db_tables: dict[str, int | None] = {}
        for table in runtime_seed_lib.TABLE_ORDER:
            if table in existing:
                target_db_tables[table] = _row_count(conn, table)
            else:
                target_db_tables[table] = None
                warnings.append(f"TABLE_ORDER table missing in target DB: {table}")

        # Mirrors runtime_seed_lib._replace_runtime_tables: TABLE_ORDER minus
        # users, restricted to tables that exist.
        tables_to_truncate = [
            table for table in runtime_seed_lib.TABLE_ORDER
            if table != "users" and table in existing
        ]

        # user_ids actually in the DB, for the users seed-membership
        # judgement. Only IDs are fetched (no password hashes / profiles)
        # and the report never lists them - only counts (PII).
        db_user_ids: set[str] = set()
        if "users" in existing:
            db_user_ids = {
                str(row["user_id"])
                for row in conn.execute("SELECT user_id FROM users").fetchall()
                if row.get("user_id")
            }

        edges = _fk_edges(conn)
        closure = _cascade_closure(edges, set(tables_to_truncate))

        fk_reference_graph: dict[str, list[str]] = {}
        for table in sorted(closure):
            referencing = sorted(
                {
                    edge["referencing_table"]
                    for edge in edges
                    if edge["referenced_table"] == table
                }
            )
            if referencing:
                fk_reference_graph[table] = referencing

        cascade_affected_tables = []
        for table in sorted(closure):
            cascade_affected_tables.append(
                {
                    "table": table,
                    "row_count": _row_count(conn, table),
                    "reason": "explicit_truncate" if table in tables_to_truncate else "fk_cascade",
                    "direct_fk_references": sorted(
                        {
                            edge["referenced_table"]
                            for edge in edges
                            if edge["referencing_table"] == table
                            and edge["referenced_table"] in closure
                        }
                    ),
                }
            )

    # --- classification + hospital-data assessment --------------------------
    data_classification: dict[str, dict[str, str]] = {}
    for table in runtime_seed_lib.TABLE_ORDER:
        info = DATA_CLASSIFICATION.get(table)
        if info is None:
            info = {
                "classification": "unknown_requires_review",
                "rationale": (
                    "table is in runtime_seed_lib.TABLE_ORDER but not covered by "
                    "the audit classification map; a human must classify it "
                    "before --replace-runtime"
                ),
            }
            warnings.append(f"unclassified TABLE_ORDER table (unknown_requires_review): {table}")
        data_classification[table] = dict(info)

    non_seed_users = _non_seed_user_ids(db_user_ids, seed_user_ids)
    evidence: list[str] = []
    hospital_data_confirmations: list[dict] = []
    for table in runtime_seed_lib.TABLE_ORDER:
        classification = data_classification[table]["classification"]
        count = target_db_tables.get(table)
        if classification not in _HOSPITAL_DATA_CLASSES or not count:
            continue
        if table == "users":
            # Seed-membership judgement instead of raw row count (see
            # _non_seed_user_ids): seed users + bootstrap 'admin' are platform
            # delivery artifacts, not hospital data.
            if not non_seed_users:
                continue
            evidence.append(
                f"users: classification={classification}, "
                f"{len(non_seed_users)} user_id(s) beyond seed membership "
                "(seed users + bootstrap 'admin'); IDs withheld to avoid PII "
                "(NOT truncated by --replace-runtime; listed for completeness)"
            )
            hospital_data_confirmations.append(
                {
                    "table": "users",
                    "rows": len(non_seed_users),
                    "reason": (
                        f"{len(non_seed_users)} hospital-created user account(s) "
                        "beyond seed membership (seed users + bootstrap 'admin'); "
                        "users is NOT truncated by --replace-runtime but marks "
                        "this DB as a live install - manual sign-off required"
                    ),
                }
            )
            continue
        note = ""
        if table not in tables_to_truncate:
            note = " (NOT truncated by --replace-runtime; listed for completeness)"
        evidence.append(f"{table}: classification={classification}, db_row_count={count}{note}")
        hospital_data_confirmations.append(
            {
                "table": table,
                "rows": count,
                "reason": (
                    f"target DB has {count} row(s) in {table} "
                    f"(classification={classification}){note}; --replace-runtime "
                    "requires manual sign-off"
                ),
            }
        )
    has_hospital_data = bool(evidence)
    existing_data_assessment = {
        "has_hospital_data": has_hospital_data,
        "evidence": evidence,
        "users_seed_membership": {
            "db_user_count": len(db_user_ids),
            "seed_user_count": len(seed_user_ids),
            "non_seed_user_count": len(non_seed_users),
            "all_db_users_covered_by_seed_or_bootstrap_admin": not non_seed_users,
        },
    }

    # --- blockers / confirmation items / warnings / next actions -------------
    # blockers = hard audit failures only (package corrupt / schema mismatch).
    # confirmation_required = "live DB needs human sign-off" items; they do
    # NOT fail the audit (ok stays true) but set requires_manual_confirmation.
    confirmation_required: list[dict] = []
    cascade_only_with_rows = [
        entry for entry in cascade_affected_tables
        if entry["reason"] == "fk_cascade" and entry["row_count"] > 0
    ]
    for entry in cascade_only_with_rows:
        confirmation_required.append(
            {
                "table": entry["table"],
                "rows": entry["row_count"],
                "reason": (
                    f"{entry['row_count']} row(s) in {entry['table']} would be "
                    "removed by TRUNCATE ... CASCADE; the table is OUTSIDE the "
                    "seed table list (FK references: "
                    f"{', '.join(entry['direct_fk_references'])})"
                ),
            }
        )
    confirmation_required.extend(hospital_data_confirmations)
    requires_manual_confirmation = bool(confirmation_required)

    if (target_db_tables.get("llm_provider") or 0) > 0:
        warnings.append(
            "llm_provider has rows; any API keys re-entered at the hospital "
            "will be cleared by --replace-runtime and must be re-entered"
        )
    for table in tables_to_truncate:
        db_count = target_db_tables.get(table) or 0
        if db_count > 0 and seed_tables.get(table, 0) == 0:
            warnings.append(
                f"seed contains 0 rows for {table} but target DB has {db_count} "
                "rows - replace would leave this table empty"
            )

    next_actions.append("take a full backup (scripts/backup.sh) before running --replace-runtime")
    next_actions.append(
        "review cascade_affected_tables (reason=fk_cascade) with hospital ops: "
        "these tables are cleared even though they are not in the seed"
    )
    if requires_manual_confirmation:
        next_actions.append(
            "review confirmation_required (and existing_data_assessment.evidence); "
            "after human sign-off, edit this report: set manual_confirmation.accepted=true "
            "and fill confirmed_by / confirmed_at"
        )
    if (target_db_tables.get("llm_provider") or 0) > 0:
        next_actions.append("re-enter LLM provider API keys after the replace import")

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": _utc_now_iso(),
        # ok = "the audit itself completed successfully" (hard failures only);
        # a live DB that merely needs sign-off is ok=true +
        # requires_manual_confirmation=true.
        "ok": not blockers,
        "requires_manual_confirmation": requires_manual_confirmation,
        "warnings": warnings,
        "blockers": blockers,
        "confirmation_required": confirmation_required,
        "next_actions": next_actions,
        "inputs": {
            "package": str(package),
            "pg_dsn_masked": _mask_dsn(pg_dsn),
        },
        "seed_package_sha256": seed_package_sha256,
        "seed_tables": seed_tables,
        "target_db_tables": target_db_tables,
        "data_classification": data_classification,
        "tables_to_truncate": tables_to_truncate,
        "fk_reference_graph": fk_reference_graph,
        "cascade_affected_tables": cascade_affected_tables,
        "existing_data_assessment": existing_data_assessment,
        "manual_confirmation": {
            "accepted": False,
            "confirmed_by": None,
            "confirmed_at": None,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only audit of the replace scope of a runtime seed package "
            "(what --replace-runtime would TRUNCATE and what CASCADE pulls in)."
        )
    )
    parser.add_argument("--package", required=True, help="runtime-seed .tar.gz (or extracted dir)")
    parser.add_argument(
        "--pg-dsn",
        default=os.environ.get("PG_DSN", ""),
        help="target PostgreSQL DSN (default: $PG_DSN)",
    )
    parser.add_argument("--output", help="write the JSON report to this path")
    args = parser.parse_args(argv)

    if not args.pg_dsn:
        parser.error("--pg-dsn is required (or set $PG_DSN)")
    package = Path(args.package)
    if not package.exists():
        parser.error(f"package not found: {package}")

    report = build_report(package=package, pg_dsn=args.pg_dsn)
    payload = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "ok": report["ok"],
                    "requires_manual_confirmation": report["requires_manual_confirmation"],
                    "report": str(output),
                    "blockers": len(report["blockers"]),
                    "confirmation_required": len(report["confirmation_required"]),
                    "warnings": len(report["warnings"]),
                },
                ensure_ascii=False,
            )
        )
    else:
        print(payload)
    # exit 0 = audit completed (even when sign-off is required); 1 = hard failure.
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
