#!/usr/bin/env python3
"""A5 Phase 2: run de-identified PPI prescriptions through the ISOLATED v2 skill,
flag-OFF (baseline) or flag-ON (ECL), via the real run_skill_sync entry + real qwen.

SAFE BY DEFAULT — sends real (de-identified, still-sensitive) clinical data to the
LLM only when you pass --confirm-real. With no --confirm-real this is a DRY RUN: it
loads the corpus, asserts the endpoint, and prints counts only — it calls NO model.

  # dry run (no LLM, no PHI sent): inspect plan
  python scripts/a5/run_acceptance.py --version-id <id> --flag off

  # real run, ONE prescription (validate the input contract first):
  python scripts/a5/run_acceptance.py --version-id <id> --flag off --confirm-real --limit 1

  # real run, whole corpus (only after --limit N is proven):
  python scripts/a5/run_acceptance.py --version-id <id> --flag on --confirm-real --execute-all

flag-OFF collects each raw result.json into storage/a5-runs/raw/ (Phase 3 input);
flag-ON records the ECL summary. Both append to the manifest ledger for cleanup.
Mirrors backend/tests/integration/test_ppi_v2_registration.py (the proven v2 entry).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# make `app.*` importable regardless of cwd
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import manifest  # noqa: E402
import runtime_guard  # noqa: E402

RUN_PURPOSE = "a5_real"  # neutral (no "ecl") so the no-pollution scan can't self-match
RAW_DIR = Path("storage/a5-runs/raw")


def _set_flag(on: bool) -> None:
    """Flip EVIDENCE_CONVERGENCE_ENABLED and rebuild settings (lru_cache; flag read at
    construction). Same-process switching needs the cache_clear (verified config.py:410/644)."""
    from app.core.config import get_settings

    os.environ["EVIDENCE_CONVERGENCE_ENABLED"] = "true" if on else "false"
    get_settings.cache_clear()
    actual = bool(get_settings().evidence_convergence_enabled)
    assert actual is on, f"EVIDENCE_CONVERGENCE_ENABLED expected {on}, settings shows {actual}"


def _read_result_json(conn, run_id: str) -> dict | None:
    """Read the agent's /output/result.json back from the persisted artifacts.

    The DB output_artifacts_json keeps the internal stored_path (sanitize strips it only
    at the client boundary, general_task_service.py:1699); fall back to the conventional
    storage/artifacts/<run_id>/result.json path."""
    from app.core.config import get_settings
    from app.core.database import fetch_one

    row = fetch_one(conn, "SELECT output_artifacts_json FROM general_runs WHERE run_id = %s", (run_id,))
    for art in json.loads((row or {}).get("output_artifacts_json") or "[]"):
        if str(art.get("path", "")).endswith("result.json"):
            sp = art.get("stored_path")
            if sp and Path(sp).is_file():
                return json.loads(Path(sp).read_text(encoding="utf-8"))
    fb = Path(get_settings().storage_root) / "artifacts" / run_id / "result.json"
    return json.loads(fb.read_text(encoding="utf-8")) if fb.is_file() else None


def _run_one(conn, *, skill_id: str, version: dict, record: dict, flag_on: bool) -> dict:
    import uuid

    from app.services.general_task_service import run_skill_sync

    run_id = str(uuid.uuid4())
    input_text = f"prescription_json: {json.dumps(record, ensure_ascii=False)}"
    input_hash = hashlib.sha256(input_text.encode("utf-8")).hexdigest()[:16]
    # ledger BEFORE the run so cleanup sees it even if the run crashes mid-flight.
    manifest.append({
        "type": "run", "run_id": run_id, "record_id": record.get("record_id"),
        "flag_on": flag_on, "input_hash": input_hash,
        "env": {"EVIDENCE_CONVERGENCE_ENABLED": os.environ.get("EVIDENCE_CONVERGENCE_ENABLED")},
    })
    result = run_skill_sync(
        conn,
        skill_id=skill_id,
        version=version,
        input_text=input_text,
        lifecycle_enforcement="active_published",
        run_purpose=RUN_PURPOSE,
        user_id="a5",
        is_admin=True,
        run_id_override=run_id,
    )
    out = {"run_id": run_id, "record_id": record.get("record_id"),
           "runtime_mode": result.get("runtime_mode"), "execution_protocol": result.get("execution_protocol")}
    result_json = _read_result_json(conn, run_id)
    if not flag_on:  # baseline: archive the raw agent output for Phase 3 offline eval
        if result_json is not None:
            RAW_DIR.mkdir(parents=True, exist_ok=True)
            (RAW_DIR / f"{record['record_id']}.json").write_text(
                json.dumps(result_json, ensure_ascii=False), encoding="utf-8")
            out["raw_saved"] = True
        out["has_ecl_summary"] = bool((result_json or {}).get("evidence_convergence_summary"))
    else:  # ECL on: the summary should be present (counts only)
        out["ecl_summary"] = (result_json or {}).get("evidence_convergence_summary")
    manifest.append({"type": "run_done", "run_id": run_id,
                     "artifact_dir": str(Path("storage/artifacts") / run_id)})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5 real run (SAFE by default; --confirm-real to send PHI)")
    ap.add_argument("--version-id", required=True)
    ap.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    ap.add_argument("--corpus", default="storage/a5-runs/corpus.jsonl")
    ap.add_argument("--flag", choices=["on", "off"], required=True)
    ap.add_argument("--limit", type=int, default=None, help="run the first N prescriptions")
    ap.add_argument("--execute-all", action="store_true", help="run the WHOLE corpus (requires --confirm-real)")
    ap.add_argument("--confirm-real", action="store_true",
                    help="REQUIRED to actually call the LLM with real clinical data")
    args = ap.parse_args(argv)

    flag_on = args.flag == "on"
    records = [json.loads(l) for l in Path(args.corpus).read_text(encoding="utf-8").splitlines() if l.strip()]

    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        from app.core.database import fetch_one

        _set_flag(flag_on)
        resolved = runtime_guard.assert_real_llm()
        vrow = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id = %s", (args.version_id,))
        if not vrow:
            raise SystemExit(f"version not found: {args.version_id}")
        version = dict(vrow)
        skill_id = version["skill_id"]

        print(f"[a5 run] corpus={len(records)} prescriptions  flag={args.flag}  "
              f"endpoint={resolved['general_task']['api_base']}  model={resolved['general_task']['model']}")

        if not args.confirm_real:
            n = len(records) if args.execute_all else (args.limit or 0)
            print(f"[DRY RUN] would run {n} prescription(s) through isolated skill {skill_id} "
                  f"(flag={args.flag}). NO model called, NO data sent.")
            print("[DRY RUN] pass --confirm-real --limit N (start with 1) to run for real.")
            return 0

        if not args.execute_all and not args.limit:
            raise SystemExit("--confirm-real requires --limit N (start with 1) or --execute-all")
        todo = records if args.execute_all else records[: args.limit]
        print(f"[a5 run] REAL: {len(todo)} prescription(s), flag={args.flag}")
        results = [_run_one(conn, skill_id=skill_id, version=version, record=r, flag_on=flag_on) for r in todo]

    # counts-only console summary (no PHI)
    ok = sum(1 for r in results if r.get("runtime_mode") == "deep_agent")
    print(f"[a5 run] done: {len(results)} run(s), {ok} reached deep_agent runtime")
    for r in results:
        line = {k: v for k, v in r.items() if k in ("run_id", "record_id", "raw_saved", "has_ecl_summary", "ecl_summary")}
        print("  ", json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
