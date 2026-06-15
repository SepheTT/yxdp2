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
RESULT_SCHEMA_VERSION = "ppi_single_agentic_findings_v1"  # mirrors evidence_convergence_service


def _positive_int(s: str) -> int:
    v = int(s)
    if v < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return v


def _assert_run_output(result_json: dict | None, *, flag_on: bool, raw_saved: bool) -> None:
    """Hard invariants on a real run's product. A2.6 proved a run can report success yet
    emit no business result.json — so a silent None must FAIL the run, not pass quietly.
    Raises AssertionError → run aborts non-zero rather than collecting nothing."""
    assert result_json is not None, "no result.json produced (run 'succeeded' but emitted no business result)"
    got = result_json.get("schema_version")
    assert got == RESULT_SCHEMA_VERSION, f"result.json schema_version={got!r} != {RESULT_SCHEMA_VERSION!r}"
    has_summary = bool(result_json.get("evidence_convergence_summary"))
    if flag_on:
        assert has_summary, "flag ON but result.json has no evidence_convergence_summary (ECL hook did not fire)"
    else:
        assert raw_saved, "flag OFF baseline must archive the raw result.json (raw_saved is False)"
        assert not has_summary, "flag OFF must have NO evidence_convergence_summary (ECL pollution leaked)"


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


def _run_one(conn, *, skill_id: str, version: dict, record: dict, flag_on: bool, run_id: str) -> dict:
    from app.services.general_task_service import run_skill_sync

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
    raw_saved = False
    if not flag_on and result_json is not None:  # archive raw agent output for Phase 3
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        (RAW_DIR / f"{record['record_id']}.json").write_text(
            json.dumps(result_json, ensure_ascii=False), encoding="utf-8")
        raw_saved = True
    # hard-assert the product BEFORE declaring the run good (else a silent no-result run passes)
    _assert_run_output(result_json, flag_on=flag_on, raw_saved=raw_saved)
    if not flag_on:
        out["raw_saved"] = raw_saved
        out["has_ecl_summary"] = bool(result_json.get("evidence_convergence_summary"))
    else:  # ECL on: the summary is present (counts only) — asserted above
        out["ecl_summary"] = result_json.get("evidence_convergence_summary")
    manifest.append({"type": "run_done", "run_id": run_id,
                     "artifact_dir": str(Path("storage/artifacts") / run_id)})
    return out


def _eligible_records(records: list[dict], *, skip_existing_raw: bool, raw_dir: Path) -> tuple[list[dict], int]:
    """Optionally drop records whose flag-OFF raw is already collected, so re-running
    extends the baseline instead of re-running (and overwriting) done prescriptions.
    Idempotent + resumable: if a batch aborts mid-way (e.g. a transient endpoint 400),
    re-running the SAME command continues where it left off. Returns (eligible, skipped)."""
    if not skip_existing_raw:
        return records, 0
    eligible = [r for r in records if not (raw_dir / f"{r['record_id']}.json").exists()]
    return eligible, len(records) - len(eligible)


def _stop_reason(*, attempts: int, raw_now: int, n_failures: int,
                 limit, execute_all: bool, target_raw_count, max_failures, continue_on_error: bool) -> str | None:
    """Pure batch stop-decision (checked at the TOP of each iteration). None = keep going."""
    if continue_on_error and max_failures is not None and n_failures > max_failures:
        return f"max-failures ({max_failures}) exceeded"
    if target_raw_count is not None and raw_now >= target_raw_count:
        return f"reached target raw count {target_raw_count}"
    if limit is not None and attempts >= limit:
        return f"reached limit ({limit} attempts)"
    return None  # execute-all (or scope satisfied) → run until eligible is exhausted


def _build_failure_record(*, record_id, run_id: str, status, error_stage, exc) -> dict:
    """Counts/codes only — NO case content. error_text is hashed, never stored verbatim."""
    return {
        "type": "run_error", "record_id": record_id, "run_id": run_id,
        "status": status, "error_stage": error_stage,
        "error_text_hash": hashlib.sha256(str(exc).encode("utf-8")).hexdigest()[:16],
    }


def _raw_count() -> int:
    return len(list(RAW_DIR.glob("*.json"))) if RAW_DIR.exists() else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5 real run (SAFE by default; --confirm-real to send PHI)")
    ap.add_argument("--version-id", required=True)
    ap.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    ap.add_argument("--corpus", default="storage/a5-runs/corpus.jsonl")
    ap.add_argument("--flag", choices=["on", "off"], required=True)
    # scope (mutually exclusive): how many to run. --execute-all silently overriding a small
    # --limit would be a corpus-wide footgun; --limit must be >= 1 (a negative slips through
    # records[:N]); --target-raw-count keeps running until raw TOTAL hits N (flag-OFF, skips
    # failed records — the right tool when a record deterministically fails and blocks the queue).
    scope = ap.add_mutually_exclusive_group()
    scope.add_argument("--limit", type=_positive_int, default=None, help="attempt the first N prescriptions (N >= 1)")
    scope.add_argument("--execute-all", action="store_true", help="run the WHOLE corpus (requires --confirm-real)")
    scope.add_argument("--target-raw-count", type=_positive_int, default=None,
                       help="flag-OFF: keep running until storage/a5-runs/raw/ holds N files (skips failed records)")
    ap.add_argument("--confirm-real", action="store_true",
                    help="REQUIRED to actually call the LLM with real clinical data")
    ap.add_argument("--skip-existing-raw", action="store_true",
                    help="flag-OFF ONLY: skip records already collected in storage/a5-runs/raw/ (idempotent baseline extend)")
    ap.add_argument("--continue-on-error", action="store_true",
                    help="batch baseline: on a per-record failure, ledger it (record_id/run_id/error_stage/"
                         "error_text_hash/status — no case content) and continue. Default is fail-fast.")
    ap.add_argument("--max-failures", type=int, default=3,
                    help="with --continue-on-error: stop the batch once failures EXCEED this (default 3)")
    args = ap.parse_args(argv)

    flag_on = args.flag == "on"
    # --skip-existing-raw / --target-raw-count key on raw/ presence, which only flag-OFF writes.
    if args.skip_existing_raw and flag_on:
        raise SystemExit("--skip-existing-raw is for flag-OFF baseline collection only (flag-ON writes no raw)")
    if args.target_raw_count is not None and flag_on:
        raise SystemExit("--target-raw-count counts flag-OFF raw files — use it with --flag off")
    records = [json.loads(l) for l in Path(args.corpus).read_text(encoding="utf-8").splitlines() if l.strip()]
    eligible, skipped = _eligible_records(records, skip_existing_raw=args.skip_existing_raw, raw_dir=RAW_DIR)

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

        print(f"[a5 run] corpus={len(records)} eligible={len(eligible)} (skipped_existing_raw={skipped}) "
              f"flag={args.flag}  endpoint={resolved['general_task']['api_base']}  model={resolved['general_task']['model']}")

        if not args.confirm_real:
            if args.target_raw_count is not None:
                n = max(0, args.target_raw_count - _raw_count())
                desc = f"up to ~{n} more to reach raw total {args.target_raw_count}"
            else:
                n = len(eligible) if args.execute_all else min(args.limit or 0, len(eligible))
                desc = f"{n}"
            print(f"[DRY RUN] would run {desc} prescription(s) through isolated skill {skill_id} "
                  f"(flag={args.flag}). NO model called, NO data sent.")
            print("[DRY RUN] pass --confirm-real --limit N (start with 1) to run for real.")
            return 0

        if not args.execute_all and not args.limit and args.target_raw_count is None:
            raise SystemExit("--confirm-real requires --limit N, --target-raw-count N, or --execute-all")
        # audit: record the verified endpoint/model for BOTH guarded tasks on every real run.
        manifest.append({"type": "runtime_guard_verified", "flag_on": flag_on, "resolved": resolved})

        import uuid
        results: list[dict] = []
        failures: list[dict] = []
        for record in eligible:
            attempts = len(results) + len(failures)
            stop = _stop_reason(attempts=attempts, raw_now=_raw_count(), n_failures=len(failures),
                                limit=args.limit, execute_all=args.execute_all,
                                target_raw_count=args.target_raw_count, max_failures=args.max_failures,
                                continue_on_error=args.continue_on_error)
            if stop:
                print(f"[a5 run] stop: {stop}")
                break
            run_id = str(uuid.uuid4())
            try:
                results.append(_run_one(conn, skill_id=skill_id, version=version, record=record,
                                        flag_on=flag_on, run_id=run_id))
            except Exception as exc:  # noqa: BLE001
                if not args.continue_on_error:
                    raise
                try:
                    conn.rollback()  # clear any aborted txn so the next iteration's queries work
                except Exception:  # noqa: BLE001
                    pass
                frow = fetch_one(conn, "SELECT status, error_stage FROM general_runs WHERE run_id = %s", (run_id,))
                fr = _build_failure_record(record_id=record.get("record_id"), run_id=run_id,
                                           status=(frow or {}).get("status"), error_stage=(frow or {}).get("error_stage"),
                                           exc=exc)
                failures.append(fr)
                manifest.append(fr)
                print(f"  [skip] {record.get('record_id')} failed "
                      f"(status={fr['status']}, stage={fr['error_stage']}); continuing")

    # counts-only console summary (no PHI)
    ok = sum(1 for r in results if r.get("runtime_mode") == "deep_agent")
    print(f"[a5 run] done: {len(results)} success, {len(failures)} failed, {ok} reached deep_agent. "
          f"raw total now {_raw_count()}.")
    for r in results:
        line = {k: v for k, v in r.items() if k in ("run_id", "record_id", "raw_saved", "has_ecl_summary", "ecl_summary")}
        print("  ", json.dumps(line, ensure_ascii=False))
    for f in failures:
        print("  [failed]", json.dumps(f, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
