#!/usr/bin/env python3
"""Read-only schema compatibility audit before an offline seed upgrade import.

Detects schema misalignment between three parties:
  1. seed package row columns        (what the middle machine exported),
  2. target DB actual columns        (information_schema),
  3. target code expected columns    (backend/app/core/database_pg.py metadata).

Alembic position is computed by reading the DB alembic_version table and
parsing backend/alembic/versions/*.py revision chains directly - no `alembic`
subprocess, so it works the same inside the offline backend container.

Blocking rules (ok=false):
  - the seed contains columns the target DB does not know (and no migration
    note exists) -> the import would fail or silently drop data;
  - a seed table does not exist in the target DB at all;
  - "install before import" is not satisfied: alembic is not at head AND the
    DB column set does not cover the code-expected column set.
  Per the install_before_import contract (alembic-at-head OR column-superset),
  an alembic stamp that is merely behind head while the DB columns already
  cover the code expectation is reported as a WARNING (stale stamp, DDL was
  applied by init_pg_tables), not a blocker.

non_expand_only_risks is a best-effort static enumeration; the backfill part
only LISTS backfill-ish function names found in database_pg.py and marks them
requires_manual_review - no automated semantic audit is pretended.

HARD RULES:
  - Strictly read-only (session forced read-only; SELECT-only statements).
  - No secrets in the report (DSN is password-masked before being recorded).

Usage:
    python3 scripts/audit_offline_schema_compatibility.py \
        --package deploy-seed/runtime-seed-xxx.tar.gz \
        --pg-dsn "$PG_DSN" \
        [--alembic-dir backend/alembic] \
        --output schema-compat-audit.json
"""
from __future__ import annotations

import argparse
import ast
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

REPORT_SCHEMA_VERSION = "offline-schema-compatibility-audit/v1"

DATABASE_PG_PATH = BACKEND_DIR / "app" / "core" / "database_pg.py"

# information_schema.data_type -> coarse type family, for low-false-positive
# type_change detection against the SQLAlchemy column types.
_DB_TYPE_FAMILIES = {
    "character varying": "text",
    "varchar": "text",
    "character": "text",
    "text": "text",
    "uuid": "text",
    "smallint": "integer",
    "integer": "integer",
    "bigint": "bigint",
    "boolean": "boolean",
    "real": "float",
    "double precision": "float",
    "numeric": "float",
    "timestamp with time zone": "timestamp",
    "timestamp without time zone": "timestamp",
    "date": "date",
    "json": "json",
    "jsonb": "json",
    "bytea": "bytea",
}

_BACKFILL_FN_RE = re.compile(
    r"^def\s+(_(?:backfill|migrate|sync|seed|ensure)\w*)\s*\(", re.MULTILINE
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _mask_dsn(dsn: str) -> str:
    masked = re.sub(r"://([^:/@]+):([^@]*)@", r"://\1:***@", dsn)
    masked = re.sub(r"(password\s*=\s*)[^\s]+", r"\1***", masked, flags=re.IGNORECASE)
    return masked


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


# --------------------------------------------------------------------------
# alembic: head from revision files, current from DB
# --------------------------------------------------------------------------

def _parse_revision_file(path: Path) -> tuple[str | None, list[str]]:
    """Return (revision, [down_revisions...]) parsed from a versions/*.py file."""
    revision: str | None = None
    down: list[str] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return None, []
    for node in tree.body:
        targets = []
        value = None
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
            value = node.value
        if not targets or value is None:
            continue
        try:
            literal = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            continue
        if "revision" in targets and isinstance(literal, str):
            revision = literal
        if "down_revision" in targets:
            if isinstance(literal, str):
                down = [literal]
            elif isinstance(literal, (tuple, list)):
                down = [str(item) for item in literal if item]
            else:
                down = []
    return revision, down


def _alembic_heads(alembic_dir: Path, warnings: list[str]) -> tuple[str | None, list[str]]:
    versions_dir = alembic_dir / "versions"
    if not versions_dir.is_dir():
        warnings.append(f"alembic versions dir not found: {versions_dir}")
        return None, []
    revisions: dict[str, list[str]] = {}
    for path in sorted(versions_dir.glob("*.py")):
        revision, down = _parse_revision_file(path)
        if revision:
            revisions[revision] = down
    if not revisions:
        warnings.append(f"no alembic revisions parsed from {versions_dir}")
        return None, []
    referenced = {d for downs in revisions.values() for d in downs}
    heads = sorted(rev for rev in revisions if rev not in referenced)
    if len(heads) > 1:
        warnings.append(f"multiple alembic heads detected: {', '.join(heads)}")
    return (heads[0] if len(heads) == 1 else ",".join(heads) or None), heads


def _alembic_current(conn, warnings: list[str]) -> str | None:
    row = conn.execute("SELECT to_regclass('public.alembic_version') AS name").fetchone()
    if not row or not row.get("name"):
        warnings.append(
            "alembic_version table missing in target DB (DB was likely initialized "
            "by init_pg_tables without alembic stamping)"
        )
        return None
    rows = conn.execute("SELECT version_num FROM alembic_version ORDER BY version_num").fetchall()
    versions = [str(r["version_num"]) for r in rows]
    if not versions:
        warnings.append("alembic_version table exists but is empty")
        return None
    if len(versions) > 1:
        warnings.append(f"multiple alembic_version rows: {', '.join(versions)}")
    return ",".join(versions)


# --------------------------------------------------------------------------
# column sets: DB / seed / code
# --------------------------------------------------------------------------

def _db_columns_detailed(conn) -> dict[str, dict[str, dict]]:
    rows = conn.execute(
        """
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    ).fetchall()
    result: dict[str, dict[str, dict]] = {}
    for row in rows:
        result.setdefault(str(row["table_name"]), {})[str(row["column_name"])] = {
            "data_type": str(row["data_type"]),
            "is_nullable": str(row["is_nullable"]) == "YES",
            "has_default": row["column_default"] is not None,
        }
    return result


def _seed_columns(manifest: dict) -> dict[str, list[str]]:
    tables = manifest.get("tables") or {}
    result: dict[str, list[str]] = {}
    for table in sorted(tables):
        columns: set[str] = set()
        for row in tables.get(table) or []:
            if isinstance(row, dict):
                columns.update(str(key) for key in row)
        result[table] = sorted(columns)
    return result


def _sqlalchemy_type_family(coltype) -> str | None:
    from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, Integer, String
    from sqlalchemy.dialects.postgresql import JSONB

    if isinstance(coltype, Boolean):
        return "boolean"
    if isinstance(coltype, BigInteger):  # before Integer (subclass)
        return "bigint"
    if isinstance(coltype, Integer):
        return "integer"
    if isinstance(coltype, Float):
        return "float"
    if isinstance(coltype, DateTime):
        return "timestamp"
    if isinstance(coltype, Date):
        return "date"
    if isinstance(coltype, JSONB):
        return "json"
    if isinstance(coltype, String):  # includes Text
        return "text"
    return None


def _code_columns_from_import() -> dict[str, dict[str, dict]]:
    """Import database_pg and reflect its SQLAlchemy metadata.

    Module import only defines Table objects on a MetaData instance; it does
    not connect to any database and executes no DDL (get_engine()/
    init_pg_tables() are functions that are never called here).
    """
    from app.core import database_pg

    result: dict[str, dict[str, dict]] = {}
    for table_name, table in database_pg.metadata.tables.items():
        cols: dict[str, dict] = {}
        for column in table.columns:
            cols[column.name] = {
                "type_family": _sqlalchemy_type_family(column.type),
                "nullable": bool(column.nullable),
                "has_server_default": column.server_default is not None,
            }
        result[str(table_name)] = cols
    return result


def _code_columns_from_ast(path: Path) -> dict[str, dict[str, dict]]:
    """Degraded fallback: parse Table("name", metadata, Column("col", ...))
    calls from database_pg.py source without importing it."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    result: dict[str, dict[str, dict]] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Table"):
            continue
        if not (node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            continue
        table_name = node.args[0].value
        cols: dict[str, dict] = {}
        for arg in node.args[1:]:
            if (
                isinstance(arg, ast.Call)
                and isinstance(arg.func, ast.Name)
                and arg.func.id == "Column"
                and arg.args
                and isinstance(arg.args[0], ast.Constant)
                and isinstance(arg.args[0].value, str)
            ):
                cols[arg.args[0].value] = {
                    "type_family": None,
                    "nullable": None,
                    "has_server_default": None,
                }
        result[table_name] = cols
    return result


def _list_backfill_functions(path: Path) -> list[str]:
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return sorted(set(_BACKFILL_FN_RE.findall(source)))


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

def build_report(*, package: Path, pg_dsn: str, alembic_dir: Path) -> dict:
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []

    # --- seed package --------------------------------------------------------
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
        seed_columns = _seed_columns(manifest)
    finally:
        if tmp:
            tmp.cleanup()

    # --- code-expected columns ------------------------------------------------
    code_source = "import"
    try:
        code_detailed = _code_columns_from_import()
    except Exception as exc:  # pragma: no cover - degraded environments only
        code_source = "ast"
        warnings.append(
            f"importing app.core.database_pg failed ({type(exc).__name__}: {exc}); "
            "code_expected_columns derived from AST parse - type/nullable risk "
            "analysis is degraded"
        )
        code_detailed = _code_columns_from_ast(DATABASE_PG_PATH)

    # --- DB state (read-only) --------------------------------------------------
    with _connect_read_only(pg_dsn) as conn:
        head, heads = _alembic_heads(alembic_dir, warnings)
        current = _alembic_current(conn, warnings)
        is_at_head = bool(head) and current is not None and set(current.split(",")) == set(heads)
        db_detailed = _db_columns_detailed(conn)

    relevant_tables = sorted(set(seed_columns) | set(code_detailed))
    db_columns = {
        table: sorted(db_detailed[table]) for table in relevant_tables if table in db_detailed
    }
    code_expected_columns = {
        table: sorted(code_detailed[table]) for table in sorted(code_detailed)
    }

    # --- diffs -------------------------------------------------------------------
    # seed_extra_columns: seed columns the target DB does not know (per table).
    seed_extra_columns: dict[str, list[str]] = {}
    seed_tables_missing_in_db: list[str] = []
    for table, columns in seed_columns.items():
        if table not in db_detailed:
            seed_tables_missing_in_db.append(table)
            continue
        extra = sorted(set(columns) - set(db_detailed[table]))
        if extra:
            seed_extra_columns[table] = extra

    # db_missing_columns: code-expected columns the DB lacks (per table).
    db_missing_columns: dict[str, list[str]] = {}
    code_tables_missing_in_db: list[str] = []
    for table, columns in code_detailed.items():
        if table not in db_detailed:
            code_tables_missing_in_db.append(table)
            db_missing_columns[table] = sorted(columns)
            continue
        missing = sorted(set(columns) - set(db_detailed[table]))
        if missing:
            db_missing_columns[table] = missing

    # --- non-expand-only risks ----------------------------------------------------
    non_expand_only_risks: list[dict] = []
    for table in sorted(set(code_detailed) & set(db_detailed)):
        code_cols = code_detailed[table]
        db_cols = db_detailed[table]
        drop_candidates = sorted(set(db_cols) - set(code_cols))
        added_candidates = sorted(set(code_cols) - set(db_cols))
        for column in drop_candidates:
            non_expand_only_risks.append(
                {
                    "table": table,
                    "column": column,
                    "kind": "drop",
                    "detail": (
                        "column exists in DB but is absent from the target code "
                        "model (database_pg.metadata); it becomes orphaned and "
                        "would be lost if a cleanup migration drops it"
                    ),
                    "requires_manual_review": True,
                }
            )
        if drop_candidates and added_candidates:
            non_expand_only_risks.append(
                {
                    "table": table,
                    "column": None,
                    "kind": "rename",
                    "detail": (
                        f"possible rename: db-only columns {drop_candidates} vs "
                        f"code-only columns {added_candidates}; verify whether a "
                        "data-carrying rename migration is required"
                    ),
                    "requires_manual_review": True,
                }
            )
        for column in sorted(set(code_cols) & set(db_cols)):
            code_family = code_cols[column].get("type_family")
            db_family = _DB_TYPE_FAMILIES.get(db_cols[column]["data_type"].lower())
            if code_family and db_family and code_family != db_family:
                non_expand_only_risks.append(
                    {
                        "table": table,
                        "column": column,
                        "kind": "type_change",
                        "detail": (
                            f"DB type {db_cols[column]['data_type']!r} (family {db_family}) "
                            f"!= code-expected family {code_family}"
                        ),
                        "requires_manual_review": True,
                    }
                )
        for column in added_candidates:
            info = code_cols[column]
            if info.get("nullable") is False and info.get("has_server_default") is False:
                non_expand_only_risks.append(
                    {
                        "table": table,
                        "column": column,
                        "kind": "not_null_without_default",
                        "detail": (
                            "code expects a NOT NULL column without server default "
                            "that is missing in the DB; adding it to a populated "
                            "table requires a backfill migration"
                        ),
                        "requires_manual_review": True,
                    }
                )
    for fn_name in _list_backfill_functions(DATABASE_PG_PATH):
        non_expand_only_risks.append(
            {
                "table": None,
                "column": None,
                "kind": "destructive_backfill",
                "detail": (
                    f"database_pg.{fn_name} runs at init/startup and rewrites rows; "
                    "enumerated only - no automated semantic audit"
                ),
                "requires_manual_review": True,
            }
        )

    # --- install-before-import -----------------------------------------------------
    superset_failures: list[str] = []
    for table, columns in code_detailed.items():
        if table not in db_detailed:
            superset_failures.append(f"{table} (table missing)")
            continue
        missing = sorted(set(columns) - set(db_detailed[table]))
        if missing:
            superset_failures.append(f"{table} (missing columns: {', '.join(missing)})")
    columns_superset = not superset_failures
    install_satisfied = is_at_head or columns_superset
    install_evidence: list[str] = [
        f"alembic current={current or 'none'} head={head or 'none'} "
        f"({'at head' if is_at_head else 'NOT at head'})",
    ]
    if columns_superset:
        install_evidence.append(
            f"DB columns cover the code-expected column set for all "
            f"{len(code_detailed)} tables in database_pg.metadata (source={code_source})"
        )
    else:
        install_evidence.append(
            "DB columns do NOT cover the code expectation: "
            + "; ".join(superset_failures[:20])
            + (" ..." if len(superset_failures) > 20 else "")
        )
    install_before_import = {
        "satisfied": install_satisfied,
        "evidence": install_evidence,
    }

    # --- blockers / warnings -----------------------------------------------------------
    for table in sorted(seed_tables_missing_in_db):
        blockers.append(
            f"seed table {table} does not exist in the target DB - run the "
            "install/upgrade (init_pg_tables / alembic upgrade head) before importing"
        )
    for table, columns in sorted(seed_extra_columns.items()):
        blockers.append(
            f"seed has column(s) unknown to the target DB: "
            f"{', '.join(f'{table}.{col}' for col in columns)} - no migration note; "
            "upgrade the target schema before importing"
        )
    if not install_satisfied:
        blockers.append(
            "install has not been executed against this DB: alembic is not at "
            "head AND the DB column set does not cover the code expectation - "
            "run the install/upgrade step (init_pg_tables / alembic upgrade head) "
            "before importing the seed"
        )
    elif not is_at_head:
        warnings.append(
            f"alembic stamp is behind head (current={current or 'none'}, "
            f"head={head or 'none'}) but DB columns already cover the code "
            "expectation; DDL was likely applied by init_pg_tables - consider "
            "`alembic stamp head` to realign"
        )

    if not install_satisfied:
        next_actions.append(
            "run the offline install/upgrade step first (hospital-offline-install.sh "
            "applies init_pg_tables; or alembic upgrade head), then re-run this audit"
        )
    if seed_extra_columns or seed_tables_missing_in_db:
        next_actions.append(
            "upgrade the deployed code/schema to a version that knows all seed "
            "columns/tables, or re-export the seed from a matching code version"
        )
    if non_expand_only_risks:
        next_actions.append(
            "review non_expand_only_risks entries (all requires_manual_review) "
            "before the upgrade import"
        )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": _utc_now_iso(),
        "ok": not blockers,
        "warnings": warnings,
        "blockers": blockers,
        "next_actions": next_actions,
        "inputs": {
            "package": str(package),
            "pg_dsn_masked": _mask_dsn(pg_dsn),
            "alembic_dir": str(alembic_dir),
            "code_expected_columns_source": code_source,
        },
        "seed_package_sha256": seed_package_sha256,
        "alembic": {
            "current": current,
            "head": head,
            "is_at_head": is_at_head,
        },
        "db_columns": db_columns,
        "seed_columns": seed_columns,
        "code_expected_columns": code_expected_columns,
        "seed_extra_columns": seed_extra_columns,
        "seed_tables_missing_in_db": sorted(seed_tables_missing_in_db),
        "db_missing_columns": db_missing_columns,
        "non_expand_only_risks": non_expand_only_risks,
        "install_before_import": install_before_import,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only schema compatibility audit between a runtime seed "
            "package, the target DB and the target code (database_pg.metadata)."
        )
    )
    parser.add_argument("--package", required=True, help="runtime-seed .tar.gz (or extracted dir)")
    parser.add_argument(
        "--pg-dsn",
        default=os.environ.get("PG_DSN", ""),
        help="target PostgreSQL DSN (default: $PG_DSN)",
    )
    parser.add_argument(
        "--alembic-dir",
        default=str(BACKEND_DIR / "alembic"),
        help="alembic directory containing versions/ (default: backend/alembic)",
    )
    parser.add_argument("--output", help="write the JSON report to this path")
    args = parser.parse_args(argv)

    if not args.pg_dsn:
        parser.error("--pg-dsn is required (or set $PG_DSN)")
    package = Path(args.package)
    if not package.exists():
        parser.error(f"package not found: {package}")

    report = build_report(
        package=package,
        pg_dsn=args.pg_dsn,
        alembic_dir=Path(args.alembic_dir),
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "ok": report["ok"],
                    "report": str(output),
                    "blockers": len(report["blockers"]),
                    "warnings": len(report["warnings"]),
                },
                ensure_ascii=False,
            )
        )
    else:
        print(payload)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
