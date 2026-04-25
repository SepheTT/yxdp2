from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from typing import Any, Mapping

from app.core.config import get_settings
from app.core.database import execute, fetch_one


QC_RUN_SCHEMA_VERSION = "v1"


def _git_output(*args: str) -> str:
    settings = get_settings()
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=settings.repo_root,
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception:
        return ""
    return completed.stdout.strip()


def build_qc_run_defaults(*, run_type: str = "full") -> dict[str, Any]:
    return {
        "source_file_id": None,
        "run_type": run_type,
        "schema_version": QC_RUN_SCHEMA_VERSION,
        "parser_version": "",
        "rulebase_version": "",
        "prompt_version": "",
        "model_name": get_settings().llm_model_name,
        "git_sha": _git_output("rev-parse", "--short", "HEAD"),
        "branch": _git_output("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty_tree": bool(_git_output("status", "--porcelain")),
    }


def upsert_qc_run_overlay(
    conn: Any,
    *,
    review_run_id: str,
    source_file_id: str | None = None,
    run_type: str = "full",
    skill_id: str | None = None,
    capability_type: str | None = "chart_qc",
) -> dict[str, Any]:
    defaults = build_qc_run_defaults(run_type=run_type)
    defaults["source_file_id"] = source_file_id

    existing = fetch_one(conn, "SELECT qc_run_id FROM qc_run WHERE review_run_id = %s", (review_run_id,))
    qc_run_id = str((existing or {}).get("qc_run_id") or review_run_id or uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO qc_run(
          qc_run_id, review_run_id, source_file_id, run_type, schema_version,
          parser_version, rulebase_version, prompt_version, model_name,
          git_sha, branch, dirty_tree, skill_id, capability_type
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (qc_run_id) DO UPDATE SET
          source_file_id = EXCLUDED.source_file_id,
          run_type = EXCLUDED.run_type,
          schema_version = EXCLUDED.schema_version,
          parser_version = EXCLUDED.parser_version,
          rulebase_version = EXCLUDED.rulebase_version,
          prompt_version = EXCLUDED.prompt_version,
          model_name = EXCLUDED.model_name,
          git_sha = EXCLUDED.git_sha,
          branch = EXCLUDED.branch,
          dirty_tree = EXCLUDED.dirty_tree,
          skill_id = COALESCE(qc_run.skill_id, EXCLUDED.skill_id),
          capability_type = COALESCE(qc_run.capability_type, EXCLUDED.capability_type)
        """,
        (
            qc_run_id,
            review_run_id,
            defaults["source_file_id"],
            defaults["run_type"],
            defaults["schema_version"],
            defaults["parser_version"],
            defaults["rulebase_version"],
            defaults["prompt_version"],
            defaults["model_name"],
            defaults["git_sha"],
            defaults["branch"],
            1 if defaults["dirty_tree"] else 0,
            skill_id,
            capability_type,
        ),
    )
    return fetch_qc_run_overlay(conn, review_run_id=review_run_id) or {"qc_run_id": qc_run_id, "review_run_id": review_run_id}


def fetch_qc_run_overlay(conn: Any, *, review_run_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT qc_run_id, review_run_id, source_file_id, run_type, schema_version,
               parser_version, rulebase_version, prompt_version, model_name,
               git_sha, branch, dirty_tree, skill_id, capability_type
        FROM qc_run
        WHERE review_run_id = %s
        """,
        (review_run_id,),
    )


def serialize_run_manifest(row: Mapping[str, Any]) -> dict[str, Any]:
    manifest = {
        "schema_version": QC_RUN_SCHEMA_VERSION,
        "qc_run_id": str(row.get("qc_run_id") or ""),
        "review_run_id": str(row.get("review_run_id") or ""),
        "source_file_id": row.get("source_file_id"),
        "run_type": str(row.get("run_type") or "full"),
        "parser_version": str(row.get("parser_version") or ""),
        "rulebase_version": str(row.get("rulebase_version") or ""),
        "prompt_version": str(row.get("prompt_version") or ""),
        "model_name": str(row.get("model_name") or ""),
        "git_sha": str(row.get("git_sha") or ""),
        "branch": str(row.get("branch") or ""),
        "dirty_tree": bool(row.get("dirty_tree")),
    }
    return manifest


def write_run_manifest(row: Mapping[str, Any]) -> Path:
    settings = get_settings()
    qc_run_id = str(row.get("qc_run_id") or row.get("review_run_id") or "").strip()
    run_dir = Path(settings.storage_root) / "qc_runs" / qc_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "run_manifest.json"
    import json

    path.write_text(json.dumps(serialize_run_manifest(row), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return path
