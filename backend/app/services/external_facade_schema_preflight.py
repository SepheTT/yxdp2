from __future__ import annotations

import argparse
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.core.config import get_settings


REQUIRED_FACADE_TABLES: tuple[str, ...] = (
    "external_tenants",
    "external_api_keys",
    "external_skill_exposures",
    "external_skill_runs",
    "external_idempotency_keys",
    "external_run_artifacts",
    "skill_version_external_interfaces",
)

REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "general_runs": ("external_run_id", "runtime_origin"),
    "review_runs": ("external_run_id", "runtime_origin"),
    "external_idempotency_keys": ("first_request_fingerprint_json", "replay_warning_json"),
    "external_run_artifacts": ("imported_file_id",),
}

RUNTIME_ORIGIN_REQUIRED_DEFAULT = "'internal'"

REQUIRED_INDEXES: dict[str, tuple[str, ...]] = {
    "general_runs": ("uq_general_runs_external_run_id",),
    "review_runs": ("uq_review_runs_external_run_id",),
    "external_api_keys": ("idx_external_api_keys_tenant_status", "uq_external_api_keys_hash"),
    "external_skill_exposures": (
        "idx_external_exposures_status",
        "idx_external_exposures_skill",
        "uq_external_exposures_global_skill",
    ),
    "external_skill_runs": (
        "idx_external_runs_tenant_status_created",
        "idx_external_runs_exposure_status",
        "idx_external_runs_worker",
    ),
    "external_idempotency_keys": ("idx_external_idempotency_run",),
    "external_run_artifacts": (
        "idx_external_artifacts_run",
        "idx_external_artifacts_tenant_created",
        "uq_external_artifacts_run_client_file",
        "uq_external_artifacts_imported_file_id",
    ),
    "skill_version_external_interfaces": (
        "idx_skill_version_external_interfaces_skill",
        "idx_skill_version_external_interfaces_schema_version",
    ),
}


@dataclass(frozen=True)
class RepoMigrationEvidence:
    git_head: str
    has_alembic_env: bool
    has_alembic_versions_dir: bool
    alembic_revision_files: list[str]
    code_model_missing_tables: list[str]
    code_model_missing_columns: dict[str, list[str]]
    code_model_missing_indexes: dict[str, list[str]]

    @property
    def has_alembic_revisions(self) -> bool:
        return bool(self.alembic_revision_files)


def _as_list(rows: list[dict[str, Any]], key: str) -> list[str]:
    return sorted(str(row.get(key) or "") for row in rows if row.get(key))


def _normalize_default(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if "::" in value:
        value = value.split("::", 1)[0].strip()
    return value.strip("()")


def _runtime_origin_column_problem(column: dict[str, Any] | None) -> str | None:
    if not column:
        return "missing"
    data_type = str(column.get("data_type") or "").lower()
    is_nullable = str(column.get("is_nullable") or "").upper()
    default = _normalize_default(column.get("column_default"))
    if data_type not in {"text", "character varying"}:
        return f"wrong_type:{data_type or 'unknown'}"
    if is_nullable != "NO":
        return "nullable"
    if default != RUNTIME_ORIGIN_REQUIRED_DEFAULT:
        return f"wrong_default:{column.get('column_default') or 'none'}"
    return None


def _normalize_sql_fragment(raw: Any) -> str:
    return " ".join(str(raw or "").replace('"', "").lower().split())


def _external_run_id_index_problem(index: dict[str, Any] | None) -> str | None:
    if not index:
        return "missing"
    if not bool(index.get("is_unique")):
        return "not_unique"

    column_names = [str(item) for item in (index.get("column_names") or []) if item]
    if column_names != ["external_run_id"]:
        return f"wrong_columns:{column_names}"

    predicate = _normalize_sql_fragment(index.get("predicate"))
    if not bool(index.get("is_partial")) or "external_run_id is not null" not in predicate:
        return "not_partial_external_run_id"
    return None


def inspect_repo_migration_evidence(repo_root: Path | None = None) -> RepoMigrationEvidence:
    root = (repo_root or get_settings().repo_root).resolve(strict=False)
    backend_root = root / "backend"
    alembic_root = backend_root / "alembic"
    versions_dir = alembic_root / "versions"
    revision_files = (
        sorted(path.relative_to(root).as_posix() for path in versions_dir.glob("*.py"))
        if versions_dir.exists()
        else []
    )

    git_head = "unknown"
    try:
        git_head = subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=str(root),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        pass

    from app.core import database_pg as db

    metadata_tables = db.metadata.tables
    missing_tables = [name for name in REQUIRED_FACADE_TABLES if name not in metadata_tables]
    missing_columns: dict[str, list[str]] = {}
    missing_indexes: dict[str, list[str]] = {}
    for table_name, columns in REQUIRED_COLUMNS.items():
        table = metadata_tables.get(table_name)
        if table is None:
            missing_columns[table_name] = list(columns)
            continue
        missing = [column for column in columns if column not in table.c]
        if missing:
            missing_columns[table_name] = missing
    for table_name, indexes in REQUIRED_INDEXES.items():
        table = metadata_tables.get(table_name)
        if table is None:
            missing_indexes[table_name] = list(indexes)
            continue
        actual = {idx.name for idx in table.indexes}
        missing = [index_name for index_name in indexes if index_name not in actual]
        if missing:
            missing_indexes[table_name] = missing

    return RepoMigrationEvidence(
        git_head=git_head,
        has_alembic_env=(alembic_root / "env.py").exists(),
        has_alembic_versions_dir=versions_dir.exists(),
        alembic_revision_files=revision_files,
        code_model_missing_tables=missing_tables,
        code_model_missing_columns=missing_columns,
        code_model_missing_indexes=missing_indexes,
    )


def inspect_schema(conn: Any, *, schema: str = "public") -> dict[str, Any]:
    required_tables = sorted(set(REQUIRED_FACADE_TABLES) | set(REQUIRED_COLUMNS))
    table_rows = conn.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = %s AND table_name = ANY(%s)
        """,
        (schema, required_tables + ["alembic_version"]),
    ).fetchall()
    existing_tables = set(_as_list([dict(row) for row in table_rows], "table_name"))

    column_rows = conn.execute(
        """
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = ANY(%s)
        ORDER BY table_name, ordinal_position
        """,
        (schema, list(REQUIRED_COLUMNS)),
    ).fetchall()
    columns_by_table: dict[str, dict[str, dict[str, Any]]] = {}
    for row in column_rows:
        item = dict(row)
        columns_by_table.setdefault(str(item["table_name"]), {})[str(item["column_name"])] = item

    index_rows = conn.execute(
        """
        SELECT
            table_class.relname AS tablename,
            index_class.relname AS indexname,
            index_meta.indisunique AS is_unique,
            index_meta.indpred IS NOT NULL AS is_partial,
            pg_get_expr(index_meta.indpred, index_meta.indrelid) AS predicate,
            pg_get_indexdef(index_meta.indexrelid) AS indexdef,
            COALESCE(
                array_remove(array_agg(index_attr.attname ORDER BY index_cols.ord), NULL),
                ARRAY[]::text[]
            ) AS column_names
        FROM pg_index index_meta
        JOIN pg_class index_class ON index_class.oid = index_meta.indexrelid
        JOIN pg_class table_class ON table_class.oid = index_meta.indrelid
        JOIN pg_namespace table_namespace ON table_namespace.oid = table_class.relnamespace
        LEFT JOIN LATERAL unnest(index_meta.indkey) WITH ORDINALITY AS index_cols(attnum, ord) ON TRUE
        LEFT JOIN pg_attribute index_attr
          ON index_attr.attrelid = table_class.oid
         AND index_attr.attnum = index_cols.attnum
        WHERE table_namespace.nspname = %s
          AND (table_class.relname = ANY(%s) OR index_class.relname = ANY(%s))
        GROUP BY
            table_class.relname,
            index_class.relname,
            index_meta.indexrelid,
            index_meta.indisunique,
            index_meta.indpred,
            index_meta.indrelid
        ORDER BY table_class.relname, index_class.relname
        """,
        (schema, list(REQUIRED_INDEXES), [idx for values in REQUIRED_INDEXES.values() for idx in values]),
    ).fetchall()
    indexes_by_table: dict[str, dict[str, dict[str, Any]]] = {}
    for row in index_rows:
        item = dict(row)
        indexes_by_table.setdefault(str(item["tablename"]), {})[str(item["indexname"])] = item

    constraint_rows = conn.execute(
        """
        SELECT table_name, constraint_name, constraint_type
        FROM information_schema.table_constraints
        WHERE table_schema = %s
          AND table_name = ANY(%s)
        ORDER BY table_name, constraint_name
        """,
        (schema, list(REQUIRED_INDEXES)),
    ).fetchall()

    alembic_versions: list[str] = []
    if "alembic_version" in existing_tables:
        rows = conn.execute(
            sql.SQL("SELECT version_num FROM {}.{} ORDER BY version_num").format(
                sql.Identifier(schema),
                sql.Identifier("alembic_version"),
            )
        ).fetchall()
        alembic_versions = _as_list([dict(row) for row in rows], "version_num")

    database_info = conn.execute(
        "SELECT current_database() AS database_name, current_schema() AS current_schema, version() AS server_version"
    ).fetchone()

    missing_tables = [name for name in REQUIRED_FACADE_TABLES if name not in existing_tables]
    missing_columns: dict[str, list[str]] = {}
    column_problems: dict[str, dict[str, str]] = {}
    for table_name, required_columns in REQUIRED_COLUMNS.items():
        table_columns = columns_by_table.get(table_name, {})
        missing = [column for column in required_columns if column not in table_columns]
        if missing:
            missing_columns[table_name] = missing
        for column in required_columns:
            if column != "runtime_origin":
                continue
            problem = _runtime_origin_column_problem(table_columns.get(column))
            if problem and problem != "missing":
                column_problems.setdefault(table_name, {})[column] = problem

    missing_indexes: dict[str, list[str]] = {}
    index_problems: dict[str, dict[str, str]] = {}
    for table_name, required_indexes in REQUIRED_INDEXES.items():
        table_indexes = indexes_by_table.get(table_name, {})
        missing = [index_name for index_name in required_indexes if index_name not in table_indexes]
        if missing:
            missing_indexes[table_name] = missing
        for index_name in ("uq_general_runs_external_run_id", "uq_review_runs_external_run_id"):
            if index_name not in table_indexes:
                continue
            problem = _external_run_id_index_problem(table_indexes[index_name])
            if problem:
                index_problems.setdefault(table_name, {})[index_name] = problem

    return {
        "schema": schema,
        "database": dict(database_info or {}),
        "alembic_version_table_present": "alembic_version" in existing_tables,
        "alembic_versions": alembic_versions,
        "existing_tables": sorted(existing_tables),
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "column_problems": column_problems,
        "missing_indexes": missing_indexes,
        "index_problems": index_problems,
        "constraints": [dict(row) for row in constraint_rows],
    }


def _has_any_required_schema(snapshot: dict[str, Any]) -> bool:
    existing_tables = set(snapshot.get("existing_tables") or [])
    if existing_tables.intersection(REQUIRED_FACADE_TABLES):
        return True
    missing_columns = snapshot.get("missing_columns") or {}
    for table_name, required_columns in REQUIRED_COLUMNS.items():
        if table_name not in existing_tables:
            continue
        if set(required_columns) - set(missing_columns.get(table_name) or []) != set():
            return True
    return False


def classify_root_cause(
    snapshot: dict[str, Any],
    repo: RepoMigrationEvidence,
    *,
    production_uses_alembic: str = "unknown",
    production_calls_init_db: str = "unknown",
) -> dict[str, Any]:
    missing_tables = list(snapshot.get("missing_tables") or [])
    missing_columns = dict(snapshot.get("missing_columns") or {})
    column_problems = dict(snapshot.get("column_problems") or {})
    missing_indexes = dict(snapshot.get("missing_indexes") or {})
    index_problems = dict(snapshot.get("index_problems") or {})
    missing_any = bool(missing_tables or missing_columns or column_problems or missing_indexes or index_problems)
    evidence: list[str] = []

    if not missing_any:
        return {
            "classification": "schema_ok",
            "confidence": "high",
            "evidence": ["all required facade tables, columns, and indexes are present"],
            "recommended_next_step": "Proceed to PR 0 metadata work; no PR -1b DDL needed for this target.",
        }

    if repo.code_model_missing_tables or repo.code_model_missing_columns or repo.code_model_missing_indexes:
        evidence.append("current database_pg.py does not model every V0.4 required object")

    if production_uses_alembic == "yes" and repo.has_alembic_env and not repo.has_alembic_revisions:
        evidence.append("Alembic is configured but this repo has no revision files")
        return {
            "classification": "missing_alembic_migration",
            "confidence": "high",
            "evidence": evidence + ["production_uses_alembic=yes"],
            "recommended_next_step": "Create an expand-only Alembic revision in PR -1b and keep database_pg.py aligned.",
        }

    if production_calls_init_db == "no":
        evidence.append("production_calls_init_db=no")
        if not repo.has_alembic_revisions:
            evidence.append("no Alembic revision exists to create missing objects")
        return {
            "classification": "no_init_db_or_missing_migration_path",
            "confidence": "medium",
            "evidence": evidence,
            "recommended_next_step": "Choose a production migration path before PR -1b; do not rely on database_pg.py alone.",
        }

    if _has_any_required_schema(snapshot):
        evidence.append("target contains only a subset of required external facade schema")
        return {
            "classification": "partial_migration",
            "confidence": "high",
            "evidence": evidence,
            "recommended_next_step": "Use PR -1b to add only missing expand-only objects and verify with this preflight.",
        }

    if production_calls_init_db == "yes":
        evidence.append("production_calls_init_db=yes but required objects are absent")
        return {
            "classification": "old_image_or_old_db_snapshot",
            "confidence": "medium",
            "evidence": evidence,
            "recommended_next_step": "Compare deployed image SHA with code schema and check whether the DB was restored from a pre-facade snapshot.",
        }

    if repo.has_alembic_env and not repo.has_alembic_revisions:
        evidence.append("Alembic environment exists but revision history is empty")
        return {
            "classification": "missing_alembic_migration",
            "confidence": "medium",
            "evidence": evidence,
            "recommended_next_step": "If production uses Alembic, PR -1b must add an expand-only revision; otherwise document init_db deployment discipline.",
        }

    return {
        "classification": "old_image_or_old_db_snapshot",
        "confidence": "low",
        "evidence": evidence + ["target has none of the required facade schema"],
        "recommended_next_step": "Audit deployed image SHA, DB snapshot age, and whether init_db or Alembic actually runs in this environment.",
    }


def inspect_target(
    *,
    name: str,
    dsn: str,
    schema: str,
    repo: RepoMigrationEvidence,
    production_uses_alembic: str,
    production_calls_init_db: str,
) -> dict[str, Any]:
    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10) as conn:
            with conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                snapshot = inspect_schema(conn, schema=schema)
        snapshot["target"] = name
        snapshot["root_cause"] = classify_root_cause(
            snapshot,
            repo,
            production_uses_alembic=production_uses_alembic,
            production_calls_init_db=production_calls_init_db,
        )
        return snapshot
    except Exception as exc:
        return {
            "target": name,
            "schema": schema,
            "error": {
                "type": exc.__class__.__name__,
                "message": str(exc),
            },
            "root_cause": {
                "classification": "target_unreachable",
                "confidence": "high",
                "evidence": [f"{exc.__class__.__name__}: {exc}"],
                "recommended_next_step": "Fix connectivity/credentials first; schema drift cannot be diagnosed without a read-only connection.",
            },
        }


def build_report(
    *,
    targets: dict[str, str],
    schema: str = "public",
    production_uses_alembic: str = "unknown",
    production_calls_init_db: str = "unknown",
    repo_root: Path | None = None,
) -> dict[str, Any]:
    repo = inspect_repo_migration_evidence(repo_root)
    target_reports = [
        inspect_target(
            name=name,
            dsn=dsn,
            schema=schema,
            repo=repo,
            production_uses_alembic=production_uses_alembic,
            production_calls_init_db=production_calls_init_db,
        )
        for name, dsn in targets.items()
    ]
    return {
        "check": "external_facade_schema_preflight_pr_1a",
        "read_only": True,
        "schema": schema,
        "required": {
            "tables": list(REQUIRED_FACADE_TABLES),
            "columns": REQUIRED_COLUMNS,
            "indexes": REQUIRED_INDEXES,
        },
        "deployment_assumptions": {
            "production_uses_alembic": production_uses_alembic,
            "production_calls_init_db": production_calls_init_db,
            "deployed_image_tag": os.getenv("DEPLOYED_IMAGE_TAG", ""),
            "deployed_git_sha": os.getenv("DEPLOYED_GIT_SHA", ""),
        },
        "repo": {
            "git_head": repo.git_head,
            "has_alembic_env": repo.has_alembic_env,
            "has_alembic_versions_dir": repo.has_alembic_versions_dir,
            "alembic_revision_files": repo.alembic_revision_files,
            "code_model_missing_tables": repo.code_model_missing_tables,
            "code_model_missing_columns": repo.code_model_missing_columns,
            "code_model_missing_indexes": repo.code_model_missing_indexes,
        },
        "targets": target_reports,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# External Facade Schema Preflight PR -1a",
        "",
        f"- Read-only: `{str(report.get('read_only')).lower()}`",
        f"- Schema: `{report.get('schema')}`",
        f"- Local git head: `{report.get('repo', {}).get('git_head', 'unknown')}`",
        f"- Alembic env present: `{report.get('repo', {}).get('has_alembic_env')}`",
        f"- Alembic revision files: `{len(report.get('repo', {}).get('alembic_revision_files') or [])}`",
        "",
        "## Current Code Model Gaps",
    ]
    repo = report.get("repo") or {}
    if repo.get("code_model_missing_tables") or repo.get("code_model_missing_columns") or repo.get("code_model_missing_indexes"):
        lines.append(f"- Missing tables in `database_pg.py`: `{repo.get('code_model_missing_tables') or []}`")
        lines.append(f"- Missing columns in `database_pg.py`: `{repo.get('code_model_missing_columns') or {}}`")
        lines.append(f"- Missing indexes in `database_pg.py`: `{repo.get('code_model_missing_indexes') or {}}`")
    else:
        lines.append("- `database_pg.py` models all required PR -1a objects.")

    for target in report.get("targets") or []:
        root = target.get("root_cause") or {}
        lines.extend(
            [
                "",
                f"## Target: `{target.get('target')}`",
                "",
                f"- Root-cause classification: `{root.get('classification')}`",
                f"- Confidence: `{root.get('confidence')}`",
                f"- Recommended next step: {root.get('recommended_next_step')}",
            ]
        )
        if target.get("error"):
            lines.append(f"- Error: `{target['error'].get('type')}: {target['error'].get('message')}`")
            continue
        lines.extend(
            [
                f"- Database: `{(target.get('database') or {}).get('database_name', '')}`",
                f"- Alembic version table present: `{target.get('alembic_version_table_present')}`",
                f"- Alembic versions: `{target.get('alembic_versions') or []}`",
                f"- Missing tables: `{target.get('missing_tables') or []}`",
                f"- Missing columns: `{target.get('missing_columns') or {}}`",
                f"- Column problems: `{target.get('column_problems') or {}}`",
                f"- Missing indexes: `{target.get('missing_indexes') or {}}`",
                f"- Index problems: `{target.get('index_problems') or {}}`",
            ]
        )
        evidence = root.get("evidence") or []
        if evidence:
            lines.append("- Evidence:")
            for item in evidence:
                lines.append(f"  - {item}")

    return "\n".join(lines) + "\n"


def parse_targets(raw_targets: list[str], raw_targets_json: str | None) -> dict[str, str]:
    targets: dict[str, str] = {}
    if raw_targets_json:
        parsed = json.loads(raw_targets_json)
        if not isinstance(parsed, dict):
            raise ValueError("--targets-json must be a JSON object mapping target name to DSN")
        targets.update({str(name): str(dsn) for name, dsn in parsed.items()})
    for raw in raw_targets:
        if "=" not in raw:
            raise ValueError("--target must use name=dsn")
        name, dsn = raw.split("=", 1)
        name = name.strip()
        dsn = dsn.strip()
        if not name or not dsn:
            raise ValueError("--target must use non-empty name=dsn")
        targets[name] = dsn
    if not targets:
        targets["dev"] = get_settings().pg_dsn
    return targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only External Skill Facade schema drift preflight for PR -1a."
    )
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        help="Target DB as name=postgresql://... Repeat for dev/staging/prod. Defaults to PG_DSN as dev.",
    )
    parser.add_argument("--targets-json", default="", help="JSON object mapping target name to DSN.")
    parser.add_argument("--schema", default=get_settings().pg_schema or "public")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--production-uses-alembic", choices=("yes", "no", "unknown"), default="unknown")
    parser.add_argument("--production-calls-init-db", choices=("yes", "no", "unknown"), default="unknown")
    args = parser.parse_args(argv)

    report = build_report(
        targets=parse_targets(args.target, args.targets_json or None),
        schema=args.schema,
        production_uses_alembic=args.production_uses_alembic,
        production_calls_init_db=args.production_calls_init_db,
    )
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
