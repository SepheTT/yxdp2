#!/usr/bin/env python3
"""A5 Phase 3: offline ECL eval over collected raw result.json files.

For each raw agent result.json (collected flag-OFF in Phase 2), run the SAME
convergence the runtime runs — deterministic gate (A4a, real bundle KB) then the
independent verifier (A4c, real qwen) — and aggregate counts-only metrics. Offline
because: (1) it isolates ECL's effect from agent nondeterminism (same raw output,
gate/verifier applied), and (2) it avoids re-running the full agent per calibration.

Load-bearing facts (verified against the runtime, 2026-06-15):
  - run_evidence_gate / run_evidence_verifier MUTATE the result in place → deepcopy first.
  - the verifier reads get_settings().llm_mock_mode → assert real LLM (runtime_guard).
  - per-call verifier latency is not exposed → monkeypatch _call_verifier to time each
    call, restore in finally (eval-only, never touches production).
  - the report is counts-only: NO converged text / quotes / conclusions are persisted.

  # real verifier (sends clinical conclusions/evidence to chocwell qwen):
  python scripts/a5/eval_offline.py --version-id <id> --confirm-real --limit 5
  # structure-only smoke (verifier forced to mock, sends nothing):
  python scripts/a5/eval_offline.py --version-id <id> --allow-mock --limit 5
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# make `app.*` importable regardless of cwd
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import manifest  # noqa: E402
import runtime_guard  # noqa: E402


def _new_eval_source_id() -> str:
    """Unique per-eval verifier source_id so cleanup can reclaim eval audit rows by id
    (the old fixed 'a5-eval' left them invisible to the run-id-based scan)."""
    import uuid
    return f"a5-eval-{uuid.uuid4().hex[:8]}"


def _load_ecl(conn, version_id: str) -> tuple[dict, str, dict]:
    """Return (ecl_config, bundle_root_path, verifier_cfg) for the isolated version."""
    from app.core.database import fetch_one
    from app.services.deep_agent_tool_runtime_service import _resolve_bundle_root_path

    row = fetch_one(
        conn,
        "SELECT bundle_root_path, evidence_convergence_json FROM skill_versions WHERE skill_version_id = %s",
        (version_id,),
    )
    if not row:
        raise SystemExit(f"version not found: {version_id}")
    raw = row["evidence_convergence_json"]
    cfg = json.loads(raw) if isinstance(raw, str) and raw else raw
    if not isinstance(cfg, dict) or cfg.get("enabled") is not True:
        raise SystemExit("version has no enabled evidence_convergence_json (not an ECL skill)")
    broot = _resolve_bundle_root_path(row["bundle_root_path"])
    vcfg = {"timeout_s": 60, "max_total_timeout_s": 180, "max_findings": 20, "max_evidence_snippets": 8}
    vcfg.update(cfg.get("verifier") or {})
    return cfg, broot, vcfg


def _finding_reason_histogram(converged: dict) -> dict:
    """Per-finding gate_reason histogram over the FINAL converged result (counts only)."""
    from app.services.evidence_convergence_service import _iter_findings

    hist: dict[str, int] = {}
    for f in _iter_findings(converged):
        if f.get("status") == "blocked" and f.get("gate_reason"):
            r = str(f["gate_reason"])
            hist[r] = hist.get(r, 0) + 1
    return hist


def _eval_one(raw: dict, ecl_config: dict, broot: str, latencies: list, *, run_id: str) -> dict:
    """Gate + verifier one raw result (on a deepcopy). latencies is filled by the
    monkeypatched _call_verifier wrapper (caller resets it per record). run_id is the
    per-eval verifier source_id (cleanup target). Counts only."""
    from app.services.evidence_convergence_service import (
        EvidenceConvergenceInputError,
        build_ecl_summary,
        run_evidence_gate,
        run_evidence_verifier,
    )

    work = copy.deepcopy(raw)
    try:
        gated = run_evidence_gate(work, ecl_config, bundle_root_path=broot)
    except EvidenceConvergenceInputError as exc:
        return {"input_invalid": True, "input_error": str(exc)[:160]}
    converged = gated["converged"]
    t0 = time.monotonic()
    verifier = run_evidence_verifier(converged, ecl_config, run_id=run_id)
    run_level = time.monotonic() - t0
    summary = build_ecl_summary(converged, verifier["trace"])
    return {
        "input_invalid": False,
        "gate": gated["gate_trace"],
        "verifier": verifier["trace"],
        "caps": verifier["caps"],
        "summary": summary,
        "finding_reasons": _finding_reason_histogram(converged),
        "run_level_verifier_elapsed_s": round(run_level, 3),
        "per_call_latencies": list(latencies),
    }


def _positive_int(s: str) -> int:
    v = int(s)
    if v < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5 offline ECL eval (gate + real verifier, counts-only)")
    ap.add_argument("--version-id", required=True, help="isolated a5-ppi-v2 skill_version_id")
    ap.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    ap.add_argument("--input-dir", default="storage/a5-runs/raw", help="dir of raw result.json files")
    ap.add_argument("--out", default="storage/a5-runs/eval-report.json", help="counts-only report path")
    # SAME safety posture as run_acceptance.py: eval sends each raw's clinical conclusions
    # + evidence snippets to the real verifier LLM, so it must be explicitly confirmed.
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--confirm-real", action="store_true",
                      help="REQUIRED to send raw clinical conclusions/evidence to the real verifier LLM")
    mode.add_argument("--allow-mock", action="store_true",
                      help="structure-only smoke: FORCE the verifier to mock, send nothing to any model")
    scope = ap.add_mutually_exclusive_group()
    scope.add_argument("--limit", type=_positive_int, default=None, help="cap number of files (N >= 1)")
    scope.add_argument("--execute-all", action="store_true", help="evaluate ALL files (real mode must opt in explicitly)")
    args = ap.parse_args(argv)

    # real mode must explicitly bound the number of files sent to the verifier (no default-all).
    if args.confirm_real and not args.execute_all and not args.limit:
        raise SystemExit("--confirm-real requires --limit N or --execute-all (no default full run)")

    import psycopg
    from psycopg.rows import dict_row

    import metrics  # noqa: E402 (scripts/a5 on path)

    if args.allow_mock:
        # force mock so NO clinical data leaves the process — verifier returns canned verdicts.
        import os

        from app.core.config import get_settings
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        assert get_settings().llm_mock_mode is True, "failed to force mock"
        print("[a5 eval] --allow-mock: verifier FORCED to mock; NO data sent to any model (structure smoke)")
    else:
        resolved = runtime_guard.assert_real_llm()
        print(f"[a5 eval] real LLM OK → {resolved['evidence_verifier']}")

    files = sorted(Path(args.input_dir).glob("*.json"))
    if not args.execute_all and args.limit is not None:
        files = files[: args.limit]
    if not files:
        raise SystemExit(f"no result.json files under {args.input_dir}")
    print(f"[a5 eval] evaluating {len(files)} raw result(s) from {args.input_dir}")

    # unique verifier source_id for THIS eval + ledger it BEFORE the loop, so cleanup can
    # reclaim the eval audit rows even if the eval crashes mid-way. (real mode only writes
    # audit rows; --allow-mock makes no real verifier call so no audit row is created.)
    eval_source_id = _new_eval_source_id()
    if args.confirm_real:
        manifest.append({"type": "eval", "eval_source_id": eval_source_id,
                         "input_dir": args.input_dir, "n_files": len(files)})
        print(f"[a5 eval] verifier source_id = {eval_source_id} (ledgered for cleanup)")

    # monkeypatch the verifier's per-call entrypoint to time each call (eval-only).
    import app.services.evidence_convergence_service as ecs

    original = ecs._call_verifier
    latencies: list = []

    def _timed(finding, sb, *, mock, timeout, run_id):
        t = time.monotonic()
        out = original(finding, sb, mock=mock, timeout=timeout, run_id=run_id)
        latencies.append({"duration_s": round(time.monotonic() - t, 3), "status": "none" if out is None else "ok"})
        return out

    records: list[dict] = []
    try:
        ecs._call_verifier = _timed
        with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
            ecl_config, broot, vcfg = _load_ecl(conn, args.version_id)
            for fp in files:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                latencies.clear()
                records.append(_eval_one(raw, ecl_config, broot, latencies, run_id=eval_source_id))
    finally:
        ecs._call_verifier = original

    report = metrics.summarize(
        records,
        verifier_timeout_s=vcfg["timeout_s"],
        max_total_timeout_s=vcfg["max_total_timeout_s"],
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[a5 eval] wrote counts-only report → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
