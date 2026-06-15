#!/usr/bin/env python3
"""A5 cleanup: delete all A5 real-run residue (PHI), provably.

Primary index = manifest.jsonl; PLUS a DB reconciliation fallback (in case a run
crashed before its manifest line was written): scan by skill_code LIKE 'a5-ppi-v2-%'
and run_purpose='a5_real'. Deletes in FK order, then artifact/snapshot/data dirs.

  --dry-run (default): list what WOULD be deleted, touch nothing.
  --execute: actually delete + assert nothing remains.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# make `app.*` importable regardless of cwd
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import manifest  # noqa: E402

A5_RUN_PURPOSE = "a5_real"
ISO_SKILL_LIKE = "a5-ppi-v2-%"
LEGACY_EVAL_SOURCE_ID = "a5-eval"  # the old fixed verifier source_id (compat: reclaim those too)


def _collect_eval_source_ids(entries: list[dict]) -> list[str]:
    """Phase-3 eval verifier source_ids to reclaim: every ledgered eval source_id PLUS the
    legacy fixed 'a5-eval' (rows created before eval got a unique per-run id)."""
    ids = {LEGACY_EVAL_SOURCE_ID}
    for e in entries:
        if e.get("type") == "eval" and e.get("eval_source_id"):
            ids.add(e["eval_source_id"])
    return sorted(ids)


def _collect(conn) -> dict:
    """Union of ledger + DB reconciliation. Returns ids/paths to delete."""
    from app.core.config import get_settings

    storage_root = Path(get_settings().storage_root)

    run_ids: set[str] = set()
    version_ids: set[str] = set()
    skill_ids: set[str] = set()

    # ledger
    for e in manifest.read():
        if e.get("type") == "publish":
            if e.get("version_id"):
                version_ids.add(e["version_id"])
            if e.get("skill_id"):
                skill_ids.add(e["skill_id"])
        if e.get("type") == "run" and e.get("run_id"):
            run_ids.add(e["run_id"])

    # DB reconciliation fallback (ledger may be incomplete)
    cur = conn.execute(
        "SELECT run_id FROM general_runs WHERE run_purpose = %s", (A5_RUN_PURPOSE,)
    )
    run_ids.update(r["run_id"] for r in cur.fetchall())
    cur = conn.execute(
        "SELECT sv.skill_version_id, sv.skill_id, sv.bundle_root_path "
        "FROM skill_versions sv JOIN skills s ON s.skill_id = sv.skill_id "
        "WHERE s.skill_code LIKE %s", (ISO_SKILL_LIKE,)
    )
    snapshot_dirs: set[str] = set()
    for r in cur.fetchall():
        version_ids.add(r["skill_version_id"])
        skill_ids.add(r["skill_id"])
        # snapshot dir = storage_root/skill-bundles/<version_id>
        snapshot_dirs.add(str(storage_root / "skill-bundles" / r["skill_version_id"]))

    # artifact dirs per run
    try:
        from app.services.general_agent_runtime_service import _get_artifacts_dir
        art_base = Path(_get_artifacts_dir())
    except Exception:
        art_base = storage_root / "artifacts"
    artifact_dirs = {str(art_base / rid) for rid in run_ids}

    # attributable LLM audit rows: the verifier writes source_kind='general_run',
    # source_id=run_id (evidence_convergence_service); those are deletable. Main-agent
    # rows can be source_kind='unknown' with no run_id → NOT attributable (reported, not
    # deleted). These rows hold metadata only (request_hash/provider/token/error), no PHI原文.
    rid_list = sorted(run_ids)
    audit_run = 0
    if rid_list:
        try:
            audit_run = conn.execute(
                "SELECT count(*) AS n FROM llm_call_audit WHERE source_id = ANY(%s) OR run_id = ANY(%s)",
                (rid_list, rid_list),
            ).fetchone()["n"]
        except Exception as exc:  # noqa: BLE001 — audit cleanup is best-effort
            audit_run = f"(count failed: {exc})"

    # Phase-3 eval verifier audit rows: source_id='a5-eval[-<uuid>]', NOT tied to an a5_real
    # run_id → the run scan above misses them. Reclaim by eval source_id (ledger + legacy).
    eval_source_ids = _collect_eval_source_ids(manifest.read())
    audit_eval = 0
    try:
        audit_eval = conn.execute(
            "SELECT count(*) AS n FROM llm_call_audit WHERE source_id = ANY(%s)", (eval_source_ids,)
        ).fetchone()["n"]
    except Exception as exc:  # noqa: BLE001
        audit_eval = f"(count failed: {exc})"

    return {
        "run_ids": rid_list,
        "skill_ids": sorted(skill_ids),
        "version_ids": sorted(version_ids),
        "snapshot_dirs": sorted(snapshot_dirs),
        "artifact_dirs": sorted(artifact_dirs),
        "data_dir": str(Path("storage/a5-runs")),
        "audit_run": audit_run,
        "eval_source_ids": eval_source_ids,
        "audit_eval": audit_eval,
    }


def _print_plan(t: dict) -> None:
    print("[a5 cleanup] would delete:")
    print(f"  general_runs / general_run_events for {len(t['run_ids'])} run(s): {t['run_ids']}")
    print(f"  isolated skill_versions: {t['version_ids']}")
    print(f"  isolated skills: {t['skill_ids']}")
    print(f"  artifact dirs: {[d for d in t['artifact_dirs']]}")
    print(f"  snapshot dirs: {t['snapshot_dirs']}")
    print(f"  llm_call_audit — run rows (verifier on a5_real runs): {t['audit_run']}")
    print(f"  llm_call_audit — eval rows (Phase-3 source_ids {t['eval_source_ids']}): {t['audit_eval']}")
    print("    note: both are metadata only; main-agent unknown-source rows are NOT attributable → left in place")
    print(f"  data dir (incl. denylist/manifest, deleted LAST): {t['data_dir']}")


def _execute(conn, t: dict) -> None:
    # FK order: events -> runs -> versions -> skills
    for rid in t["run_ids"]:
        conn.execute("DELETE FROM general_run_events WHERE run_id = %s", (rid,))
    for rid in t["run_ids"]:
        conn.execute("DELETE FROM general_runs WHERE run_id = %s", (rid,))
    for vid in t["version_ids"]:
        conn.execute("DELETE FROM skill_versions WHERE skill_version_id = %s", (vid,))
    for sid in t["skill_ids"]:
        conn.execute("DELETE FROM skills WHERE skill_id = %s", (sid,))
    # best-effort: attributable audit rows (no FK; metadata only, not PHI原文). Two kinds:
    # run-verifier rows (source_id/run_id == a5_real run_id) + Phase-3 eval rows (eval source_id).
    deleted_run_audit = deleted_eval_audit = 0
    try:
        if t["run_ids"]:
            cur = conn.execute(
                "DELETE FROM llm_call_audit WHERE source_id = ANY(%s) OR run_id = ANY(%s)",
                (t["run_ids"], t["run_ids"]),
            )
            deleted_run_audit = cur.rowcount
        if t["eval_source_ids"]:
            cur = conn.execute(
                "DELETE FROM llm_call_audit WHERE source_id = ANY(%s)", (t["eval_source_ids"],)
            )
            deleted_eval_audit = cur.rowcount
    except Exception as exc:  # noqa: BLE001
        print(f"[a5 cleanup] WARN: audit delete failed (left in place): {exc}")
    conn.commit()
    for d in t["artifact_dirs"] + t["snapshot_dirs"]:
        shutil.rmtree(d, ignore_errors=True)
    # data dir (manifest + denylist) deleted LAST so scans could use it first
    shutil.rmtree(t["data_dir"], ignore_errors=True)

    # assert clean
    left = conn.execute(
        "SELECT count(*) AS n FROM skills WHERE skill_code LIKE %s", (ISO_SKILL_LIKE,)
    ).fetchone()["n"]
    left_runs = conn.execute(
        "SELECT count(*) AS n FROM general_runs WHERE run_purpose = %s", (A5_RUN_PURPOSE,)
    ).fetchone()["n"]
    assert left == 0, f"isolated skills remain: {left}"
    assert left_runs == 0, f"a5_real runs remain: {left_runs}"
    for d in t["artifact_dirs"] + t["snapshot_dirs"] + [t["data_dir"]]:
        assert not Path(d).exists(), f"path remains: {d}"
    print(f"[a5 cleanup] deleted llm_call_audit rows: {deleted_run_audit} run + {deleted_eval_audit} eval "
          "(metadata only); any main-agent unknown-source rows are left in place (not attributable).")
    print("[a5 cleanup] DONE — DB + files clean (asserted no a5-ppi-v2-% / a5_real / dirs remain).")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5 cleanup (ledger + DB reconciliation)")
    ap.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    ap.add_argument("--execute", action="store_true", help="actually delete (default: dry-run)")
    args = ap.parse_args(argv)

    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        targets = _collect(conn)
        _print_plan(targets)
        if not args.execute:
            print("[dry-run] nothing deleted. pass --execute to delete.")
            return 0
        _execute(conn, targets)
    return 0


if __name__ == "__main__":
    sys.exit(main())
