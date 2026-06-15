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

  python scripts/a5/eval_offline.py --version-id <id> --dsn ... [--input-dir DIR] [--limit N]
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
import runtime_guard  # noqa: E402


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


def _eval_one(raw: dict, ecl_config: dict, broot: str, latencies: list) -> dict:
    """Gate + verifier one raw result (on a deepcopy). latencies is filled by the
    monkeypatched _call_verifier wrapper (caller resets it per record). Counts only."""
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
    verifier = run_evidence_verifier(converged, ecl_config, run_id="a5-eval")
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5 offline ECL eval (gate + real verifier, counts-only)")
    ap.add_argument("--version-id", required=True, help="isolated a5-ppi-v2 skill_version_id")
    ap.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    ap.add_argument("--input-dir", default="storage/a5-runs/raw", help="dir of raw result.json files")
    ap.add_argument("--limit", type=int, default=None, help="cap number of files (cost control)")
    ap.add_argument("--out", default="storage/a5-runs/eval-report.json", help="counts-only report path")
    ap.add_argument("--allow-mock", action="store_true", help="skip the real-LLM assert (structure smoke only)")
    args = ap.parse_args(argv)

    import psycopg
    from psycopg.rows import dict_row

    import metrics  # noqa: E402 (scripts/a5 on path)

    if not args.allow_mock:
        resolved = runtime_guard.assert_real_llm()
        print(f"[a5 eval] real LLM OK → {resolved['evidence_verifier']}")

    files = sorted(Path(args.input_dir).glob("*.json"))
    if args.limit is not None:
        files = files[: args.limit]
    if not files:
        raise SystemExit(f"no result.json files under {args.input_dir}")
    print(f"[a5 eval] evaluating {len(files)} raw result(s) from {args.input_dir}")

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
                records.append(_eval_one(raw, ecl_config, broot, latencies))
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
