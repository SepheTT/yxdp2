#!/usr/bin/env python3
"""D3: Review service end-to-end smoke test.

Tests the full create_review → finalize pipeline to verify:
- run.status == 'success'
- trace_json present with unit_outcomes
- findings table populated
- audit_runs table populated
- KB evidence linked (or no skill_kb_hits=0 warning)

Requires: PG, Redis, KB infrastructure running.

Usage:
    cd backend && source .venv/bin/activate
    python scripts/review_service_smoke.py
    python scripts/review_service_smoke.py --skill-id <id> --case-id <id>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.database import fetch_all, fetch_one, get_conn
from app.schemas.reviews import CreateReviewRequest, RuntimeOptions

SKILL_ID = "d84fdbc3-f37b-40a2-8a30-735b718497aa"
DEFAULT_CASE_ID = "db7a9621-b72b-48f5-b381-73ad5eaf9474"


def _check(label: str, ok: bool, detail: str = "") -> bool:
    status = "OK" if ok else "FAIL"
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    return ok


def _resolve_user_id(conn, explicit: str | None) -> str:
    """Resolve the user_id for the smoke test.

    If --user-id is given, use it directly.  Otherwise look up the 'admin'
    user so the smoke covers user-scoped visibility paths.  Falls back to
    'system' only when no admin user exists.
    """
    if explicit:
        return explicit

    from app.services.auth_service import get_user_by_username
    admin = get_user_by_username(conn, "admin")
    if admin:
        print(f"  resolved user: admin ({admin['user_id']})")
        return admin["user_id"]

    print("  WARNING: no 'admin' user found, falling back to user_id='system' "
          "— user-scoped visibility will NOT be exercised")
    return "system"


def run_smoke(skill_id: str, case_id: str, *, user_id: str | None = None) -> bool:
    """Run the E2E smoke test. Returns True if all checks pass."""
    from app.services.review_service import create_review

    print(f"=== D3: Review Service E2E Smoke ===")
    print(f"  skill_id: {skill_id}")
    print(f"  case_id:  {case_id}")
    print()

    conn = get_conn()
    try:
        resolved_user = _resolve_user_id(conn, user_id)
        print(f"  user_id:  {resolved_user}")
        print()

        # ── Step 1: Create review (synchronous) ────────────────────────
        print("Creating review (synchronous)...")
        payload = CreateReviewRequest(
            case_name="D3 smoke test",
            patient_id_masked="smoke-test",
            file_ids=[],
            review_types=["stroke_medication_review"],
            runtime_options=RuntimeOptions(selected_skill_ids=[skill_id]),
        )
        run_id, status = create_review(
            conn,
            payload,
            user_id=resolved_user,
            case_id_override=case_id,
        )
        conn.commit()
        print(f"  run_id: {run_id}")
        print()

        # ── Step 2: Verify DB state ───────────────────────────────────
        print("Verifying DB state...")
        results: list[bool] = []

        # 2a. review_runs.status
        run_row = fetch_one(conn, """
            SELECT status, trace_json, warning_text, error_text
            FROM review_runs WHERE run_id = %s
        """, (run_id,))
        results.append(_check(
            "run.status == 'success'",
            run_row is not None and run_row["status"] == "success",
            f"actual={run_row['status']}" if run_row else "row not found",
        ))

        # 2b. trace_json present
        trace_raw = run_row["trace_json"] if run_row else None
        trace = json.loads(trace_raw) if isinstance(trace_raw, str) else trace_raw
        results.append(_check(
            "trace_json is not NULL",
            trace is not None,
        ))

        # 2c. trace_json contains unit_outcomes
        has_outcomes = isinstance(trace, dict) and "unit_outcomes" in trace
        outcome_count = len(trace.get("unit_outcomes", [])) if has_outcomes else 0
        results.append(_check(
            "trace_json has unit_outcomes",
            has_outcomes and outcome_count > 0,
            f"count={outcome_count}",
        ))

        # 2d. trace_json contains llm_events
        has_llm = isinstance(trace, dict) and len(trace.get("llm_events", [])) > 0
        results.append(_check(
            "trace_json has llm_events",
            has_llm,
            f"count={len(trace.get('llm_events', []))}" if isinstance(trace, dict) else "",
        ))

        # 2e. findings table populated
        finding_count = fetch_one(conn, """
            SELECT count(*) as cnt FROM findings WHERE run_id = %s
        """, (run_id,))
        cnt = finding_count["cnt"] if finding_count else 0
        results.append(_check(
            "findings table has records",
            cnt > 0,
            f"count={cnt}",
        ))

        # 2f. audit_runs table populated
        audit_row = fetch_one(conn, """
            SELECT audit_id, retrieval_trace_json
            FROM audit_runs WHERE run_id = %s
        """, (run_id,))
        results.append(_check(
            "audit_runs table has record",
            audit_row is not None,
        ))

        # 2g. Evidence links exist OR no "skill_kb_hits=0" warning
        evidence_count = fetch_one(conn, """
            SELECT count(*) as cnt FROM evidence_links
            WHERE finding_id IN (SELECT finding_id FROM findings WHERE run_id = %s)
        """, (run_id,))
        ev_cnt = evidence_count["cnt"] if evidence_count else 0
        warnings = run_row.get("warning_text", "") or "" if run_row else ""
        kb_zero_warning = "skill_kb_hits=0" in str(warnings)
        results.append(_check(
            "KB evidence linked (or no kb_hits=0 warning)",
            ev_cnt > 0 or not kb_zero_warning,
            f"evidence_links={ev_cnt}, kb_zero_warning={kb_zero_warning}",
        ))

        # ── Summary ───────────────────────────────────────────────────
        print()
        passed = sum(results)
        total = len(results)
        all_ok = all(results)
        print(f"Result: {passed}/{total} checks passed {'✓' if all_ok else '✗'}")

        return all_ok

    except Exception as exc:
        print(f"\nSMOKE TEST FAILED with exception: {exc}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="D3: Review service E2E smoke test")
    parser.add_argument("--skill-id", default=SKILL_ID, help="Skill ID to test")
    parser.add_argument("--case-id", default=DEFAULT_CASE_ID, help="Case ID to use")
    parser.add_argument("--user-id", default=None,
                        help="User ID for the review (default: auto-resolve admin user)")
    args = parser.parse_args()

    ok = run_smoke(args.skill_id, args.case_id, user_id=args.user_id)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
