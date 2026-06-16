#!/usr/bin/env python3
"""A5 metrics: aggregate per-record ECL eval results into a counts-only report.

Pure functions — no DB, no LLM, no PHI. The output is exactly what may be committed:
counts, rates, gate_reason histogram, latency percentiles. NEVER per-case text,
quotes, conclusions, or prescription fields. Unit-tested with synthetic traces.

Per-record input shape (built by eval_offline.py, one per raw result.json):
  {
    "input_invalid": bool,                 # gate raised EvidenceConvergenceInputError
    "gate":    {"checked","blocked","by_reason":{reason:int}},
    "verifier":{"checked","stripped","downgraded","degraded","model_purpose"},
    "caps":    {"verifier_cap_exceeded"?:int,"verifier_budget_exceeded"?:bool,
                "evidence_snippets_truncated"?:int},
    "summary": {"status","finding_count","blocked_count","degraded_count"},
    "finding_reasons": {gate_reason:int},  # post-convergence per-finding gate_reason histogram
    "run_level_verifier_elapsed_s": float,
    "per_call_latencies": [{"duration_s":float,"status":"ok"|"none"}],
  }
"""
from __future__ import annotations


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile (p in [0,100]). Empty → 0.0."""
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return 0.0
    if p <= 0:
        return xs[0]
    if p >= 100:
        return xs[-1]
    # nearest-rank: ceil(p/100 * N) - 1
    import math
    k = max(0, min(len(xs) - 1, math.ceil(p / 100.0 * len(xs)) - 1))
    return xs[k]


def _merge_counts(dst: dict, src: dict) -> None:
    for k, v in (src or {}).items():
        dst[k] = dst.get(k, 0) + int(v)


def summarize(records: list[dict], *, verifier_timeout_s: float, max_total_timeout_s: float) -> dict:
    """Aggregate per-record evals → counts-only report (Phase 3 metrics + Phase 4 gates)."""
    n = len(records)
    n_invalid = sum(1 for r in records if r.get("input_invalid"))
    valid = [r for r in records if not r.get("input_invalid")]

    findings_total = blocked_total = degraded_total = 0
    downgraded_total = invalid_citation_total = evidence_stripped_total = modified_total = 0
    gate_reason_hist: dict[str, int] = {}
    verifier_checked = verifier_stripped = verifier_downgraded = 0
    caps_hist: dict[str, int] = {}
    runs_budget_exceeded = runs_cap_exceeded = 0

    per_call: list[float] = []
    per_call_unavailable = 0
    run_levels: list[float] = []

    for r in valid:
        s = r.get("summary") or {}
        findings_total += int(s.get("finding_count", 0))
        blocked_total += int(s.get("blocked_count", 0))
        degraded_total += int(s.get("degraded_count", 0))
        downgraded_total += int(s.get("downgraded_to_insufficient_count", 0))
        invalid_citation_total += int(s.get("invalid_citation_count", 0))
        evidence_stripped_total += int(s.get("evidence_stripped_count", 0))
        modified_total += int(s.get("gate_modified_count", 0))
        # finding_reasons = the FINAL converged per-finding gate_reason histogram. It
        # already contains both gate-phase blocks (they persist on the finding) and
        # verifier-phase blocks — so it is the single source of truth. Do NOT also merge
        # gate.by_reason or gate-phase reasons would be double-counted.
        _merge_counts(gate_reason_hist, r.get("finding_reasons") or {})
        v = r.get("verifier") or {}
        verifier_checked += int(v.get("checked", 0))
        verifier_stripped += int(v.get("stripped", 0))
        verifier_downgraded += int(v.get("downgraded", 0))
        caps = r.get("caps") or {}
        if caps.get("verifier_budget_exceeded"):
            runs_budget_exceeded += 1
            caps_hist["verifier_budget_exceeded"] = caps_hist.get("verifier_budget_exceeded", 0) + 1
        if caps.get("verifier_cap_exceeded"):
            runs_cap_exceeded += 1
            caps_hist["verifier_cap_exceeded"] = caps_hist.get("verifier_cap_exceeded", 0) + int(caps["verifier_cap_exceeded"])
        if caps.get("evidence_snippets_truncated"):
            caps_hist["evidence_snippets_truncated"] = caps_hist.get("evidence_snippets_truncated", 0) + int(caps["evidence_snippets_truncated"])
        for c in r.get("per_call_latencies") or []:
            per_call.append(float(c.get("duration_s", 0.0)))
            if c.get("status") == "none":
                per_call_unavailable += 1
        rl = r.get("run_level_verifier_elapsed_s")
        if rl is not None:
            run_levels.append(float(rl))

    # verifier_unavailable surfaces as a per-finding gate_reason on the converged result.
    verifier_unavailable = gate_reason_hist.get("verifier_unavailable", 0)

    nv = len(valid)
    per_call_p95 = percentile(per_call, 95)
    run_level_p95 = percentile(run_levels, 95)
    per_call_over = sum(1 for d in per_call if d > verifier_timeout_s)
    run_over = sum(1 for d in run_levels if d > max_total_timeout_s)

    report = {
        "n_records": n,
        "n_input_invalid": n_invalid,
        "n_valid": nv,
        "findings": {
            "total": findings_total,
            "blocked": blocked_total,
            "blocked_rate": round(blocked_total / findings_total, 4) if findings_total else 0.0,
            "degraded": degraded_total,
            "degraded_rate": round(degraded_total / findings_total, 4) if findings_total else 0.0,
            "modifications": {
                "downgraded_to_insufficient": downgraded_total,
                "invalid_citation": invalid_citation_total,
                "evidence_stripped": evidence_stripped_total,
                "gate_modified": modified_total,
            },
        },
        "gate_reason_histogram": dict(sorted(gate_reason_hist.items())),
        "verifier": {
            "checked": verifier_checked,
            "evidence_stripped": verifier_stripped,
            "downgraded_to_blocked": verifier_downgraded,
            "unavailable_findings": verifier_unavailable,
        },
        "caps_histogram": dict(sorted(caps_hist.items())),
        "latency": {
            "verifier_timeout_s": verifier_timeout_s,
            "max_total_timeout_s": max_total_timeout_s,
            "per_call_count": len(per_call),
            "per_call_p50_s": round(percentile(per_call, 50), 3),
            "per_call_p95_s": round(per_call_p95, 3),
            "per_call_max_s": round(percentile(per_call, 100), 3),
            "per_call_over_timeout": per_call_over,
            "per_call_unavailable": per_call_unavailable,
            "run_level_p50_s": round(percentile(run_levels, 50), 3),
            "run_level_p95_s": round(run_level_p95, 3),
            "run_level_max_s": round(percentile(run_levels, 100), 3),
            "run_over_budget": run_over,
        },
        # Phase 4 product-layer gates (temp thresholds; clinical miss-kill is manual, non-blocking).
        "gates": {
            "per_call_p95_within_timeout": bool(per_call_p95 <= verifier_timeout_s),
            "run_level_p95_within_budget": bool(run_level_p95 <= max_total_timeout_s),
            "budget_exceeded_rate": round(runs_budget_exceeded / nv, 4) if nv else 0.0,
            "cap_exceeded_rate": round(runs_cap_exceeded / nv, 4) if nv else 0.0,
            "input_invalid_rate": round(n_invalid / n, 4) if n else 0.0,
        },
    }
    return report
