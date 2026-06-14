#!/usr/bin/env python3
"""publish_ppi_single_agentic_v2_skill.py — register PPI-Single Agentic v2 (ECL pilot).

Mirrors publish_yibao_appeal_skill.py's publish sequence (deep_agent + tool_runtime_v1,
direct-SQL re-assert of is_published / launch_contract / status='published') and ADDS
the evidence_convergence_json write so the ECL declaration survives. launch_contract,
evidence_convergence and agent_policy are read from <bundle_root>/skill.pkg.json — the
v2 bundle is the single source of truth (Phase A A0-6), not a hardcoded constant.

publish() takes a live conn (so tests can drive it inside a rolled-back transaction);
the CLI wrapper opens the psycopg connection. ECL is written via the direct-SQL
re-assert (like launch_contract), because create_skill_version on a brand-new skill
downgrades runtime columns — the re-assert UPDATE is the authoritative write.

Dry-run (no --execute): verify bundle preflight + that app imports resolve; touches no
DB. --execute MUTATES the target DB.

  PYTHONPATH=backend python scripts/publish_ppi_single_agentic_v2_skill.py            # dry-run
  PYTHONPATH=backend python scripts/publish_ppi_single_agentic_v2_skill.py \
      --execute --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
# Make `import app.*` resolve when run as `python scripts/...` (R10-P1-5).
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

DEFAULT_SKILL_CODE = "platform-ppi-single-agentic-v2"
DEFAULT_SKILL_NAME = "PPI-Single Agentic点评V2"
DEFAULT_BUNDLE_ROOT = str(ROOT / "storage" / "skill-templates" / "ppi-single-agentic-v2")
# snapshot root defaults LAZILY to get_settings().storage_root / "skill-bundles" (the durable
# user-data dir, mirroring skill_snapshot_service) — NEVER a repo/worktree path, which is
# ephemeral and would leave a published version dangling once the worktree is cleaned.

CLINICAL_INTENT = (
    "PPI 单药点评（Agentic v2，证据收敛层试点）：所有非证据不足结论必须有可核验原文证据。"
)
METHOD_VERSION = "ppi-single-agentic-v2/v2.0.0"


def _read_pkg(bundle_root: str) -> dict[str, Any]:
    """Read + preflight the v2 bundle's skill.pkg.json (launch_contract / ECL / policy)."""
    pkg_path = Path(bundle_root) / "skill.pkg.json"
    if not pkg_path.is_file():
        raise FileNotFoundError(f"bundle skill.pkg.json missing: {pkg_path}")
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    for key in ("launch_contract", "evidence_convergence", "agent_policy"):
        if not isinstance(pkg.get(key), dict):
            raise ValueError(f"skill.pkg.json missing/invalid '{key}': {pkg_path}")
    return pkg


def _snapshot_bundle(canonical_root: str, snapshot_root: str, version_id: str) -> str:
    """Copy the canonical bundle into an immutable per-version snapshot dir so later edits
    to the canonical dir never mutate an already-published version. version_id is a fresh
    uuid — a pre-existing dir means a collision/bug, so fail loudly (never overwrite)."""
    dst = Path(snapshot_root) / version_id
    if dst.exists():
        raise FileExistsError(f"snapshot already exists (version_id collision?): {dst}")
    shutil.copytree(canonical_root, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return str(dst.resolve())


def publish(
    conn: Any,
    *,
    skill_code: str = DEFAULT_SKILL_CODE,
    skill_name: str = DEFAULT_SKILL_NAME,
    bundle_root: str = DEFAULT_BUNDLE_ROOT,
    snapshot_root: str | None = None,
    do_commit: bool = True,
) -> dict[str, Any]:
    from app.core.config import get_settings
    from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
    from app.services.skill_service import create_skill, create_skill_version

    # Snapshots live under the DURABLE storage root (not the ephemeral repo/worktree), so a
    # published version's bundle_root_path survives worktree cleanup.
    if snapshot_root is None:
        snapshot_root = str(get_settings().storage_root / "skill-bundles")

    pkg = _read_pkg(bundle_root)
    launch_contract = pkg["launch_contract"]
    evidence_convergence = pkg["evidence_convergence"]
    agent_policy = pkg["agent_policy"]

    updated_by = "ppi-single-agentic-v2-publish-script"
    # 1. ensure skill — EXACT skill_code match (never the OR-name lookup yibao uses,
    #    so an isolated UUID-coded test run can't collide with the real v2 skill).
    existing = fetch_one(
        conn,
        "SELECT skill_id FROM skills WHERE skill_code = %s ORDER BY created_at DESC LIMIT 1",
        (skill_code,),
    )
    if existing:
        skill_id = str(existing["skill_id"])
        execute(
            conn,
            """
            UPDATE skills
               SET skill_name = %s, skill_category = %s, applicable_review_type = %s,
                   skill_scope = %s, capability_type = %s, execution_profile = %s,
                   skill_kind = %s, domain_engine = %s, capability_family = %s,
                   owner_user_id = %s, visibility_scope = %s, updated_by = %s, updated_at = %s
             WHERE skill_id = %s
            """,
            (
                skill_name, "compliance", "ppi_compliance", "general", "general_assistant",
                "general_flexible", "package", "general", "general", "system", "system",
                updated_by, utc_now_iso(), skill_id,
            ),
        )
    else:
        skill_id = str(
            create_skill(
                conn,
                {
                    "skill_name": skill_name,
                    "skill_code": skill_code,
                    "skill_category": "compliance",
                    "applicable_review_type": "ppi_compliance",
                    "execution_profile": "general_flexible",
                    "skill_scope": "general",
                    "capability_type": "general_assistant",
                    "skill_kind": "package",
                    "domain_engine": "general",
                    "capability_family": "general",
                    "owner_user_id": "system",
                    "updated_by": updated_by,
                    "visibility_scope": "system",
                },
            )
        )

    # 2. demote any existing published versions (idempotent).
    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))

    # 3. create version. launch_contract is passed AND re-asserted (yibao double-write);
    #    create_skill_version downgrades runtime cols on a brand-new skill, fixed in step 4.
    version_id = str(
        create_skill_version(
            conn,
            skill_id,
            {
                "version_label": f"ppi-single-agentic-v2-{uuid.uuid4().hex[:8]}",
                "clinical_intent": CLINICAL_INTENT,
                "runtime_mode": "deep_agent",
                "runtime_adapter": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
                "agent_policy": agent_policy,
                "validation_result": "ok",
                "validation_messages": ["ppi_single_agentic_v2_deep_agent_bundle"],
                "launch_contract": launch_contract,
                "entry_shell_policy": "auto",
                "method_version": METHOD_VERSION,
            },
        )
    )

    # 3b. Snapshot the bundle into an immutable per-version dir (A3.S). bundle_root_path
    #     points at the snapshot, so later canonical edits never mutate this published version.
    snapshot_path = _snapshot_bundle(bundle_root, snapshot_root, version_id)
    try:
        # 4. re-assert published runtime columns + launch_contract + ECL (mirror yibao :509;
        #    evidence_convergence_json is the Phase A addition — the authoritative ECL write).
        release_note = (
            "ppi_single_agentic v2.0.0: deep_agent + tool_runtime_v1; "
            "evidence-convergence (ECL) pilot."
        )
        execute(
            conn,
            """
            UPDATE skill_versions
               SET is_published         = 1,
                   release_note         = %s,
                   runtime_mode         = 'deep_agent',
                   runtime_adapter      = 'deep_agent',
                   execution_protocol   = 'tool_runtime_v1',
                   bundle_root_path     = %s,
                   bundle_status        = 'ready',
                   runtime_status       = 'ready',
                   launch_contract_json = %s,
                   entry_shell_policy   = 'auto',
                   compatibility_status = 'compatible',
                   evidence_convergence_json = %s
             WHERE skill_id = %s AND skill_version_id = %s
            """,
            (
                release_note,
                snapshot_path,
                dumps_json(launch_contract),
                dumps_json(evidence_convergence),
                skill_id,
                version_id,
            ),
        )

        # 5. publish the skill (mirror yibao :571; else status stays draft and
        #    active_published lookup can't find it).
        execute(
            conn,
            "UPDATE skills SET status = 'published', updated_at = %s WHERE skill_id = %s",
            (utc_now_iso(), skill_id),
        )
    except Exception:
        # Only PRE-commit DB failures clean the snapshot. Cleaning after a commit that may
        # have reached the DB would dangle a published version — keep the orphan instead.
        shutil.rmtree(snapshot_path, ignore_errors=True)
        raise
    if do_commit:
        conn.commit()   # if commit throws, KEEP the snapshot (DB may already point at it)
    return {"skill_id": skill_id, "version_id": version_id, "skill_code": skill_code}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Publish PPI-Single Agentic v2 (ECL pilot) into the target Postgres DB.",
    )
    parser.add_argument("--dsn", help="Postgres DSN (required with --execute)")
    parser.add_argument("--bundle-root", default=DEFAULT_BUNDLE_ROOT)
    parser.add_argument("--snapshot-root", default=None,
                        help="immutable snapshot dir root; default = durable storage_root/skill-bundles")
    parser.add_argument("--execute", action="store_true", help="MUTATE the DB (default: dry-run)")
    args = parser.parse_args()

    pkg = _read_pkg(args.bundle_root)
    print(
        f"[dry-run] bundle OK: launch_contract.mode={pkg['launch_contract'].get('mode')}, "
        f"evidence_convergence.enabled={pkg['evidence_convergence'].get('enabled')}"
    )
    import app.services.skill_service  # noqa: F401 — smoke that app imports resolve

    if not args.execute:
        print("[dry-run] imports OK; pass --execute --dsn ... to mutate the DB.")
        return 0
    if not args.dsn:
        print("ERROR: --execute requires --dsn", file=sys.stderr)
        return 2

    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        result = publish(conn, bundle_root=args.bundle_root, snapshot_root=args.snapshot_root, do_commit=True)
    print(f"[done] published skill_id={result['skill_id']} version_id={result['version_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
