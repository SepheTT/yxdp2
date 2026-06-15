#!/usr/bin/env python3
"""A5 Phase 0: publish the v2 (ECL) bundle to an ISOLATED skill_code.

Reuses publish_ppi_single_agentic_v2_skill.publish() with skill_code
`a5-ppi-v2-<uuid>` so A5 never touches the canonical PPI skill's published state.
Records the isolated ids + the endpoint authorization into the manifest ledger.

No PHI, no LLM — this only registers/publishes the skill version + snapshot.
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/
sys.path.insert(0, str(Path(__file__).resolve().parent))      # scripts/a5/
# make `app.*` importable regardless of cwd
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import manifest  # noqa: E402
import publish_ppi_single_agentic_v2_skill as pub  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5: publish v2 to an isolated skill_code")
    ap.add_argument("--dsn", help="Postgres DSN (required with --execute)")
    ap.add_argument("--execute", action="store_true", help="MUTATE the DB (default: dry-run)")
    args = ap.parse_args(argv)

    skill_code = f"a5-ppi-v2-{uuid.uuid4().hex[:8]}"
    pkg = pub._read_pkg(pub.DEFAULT_BUNDLE_ROOT)
    print(f"[a5 publish] isolated skill_code = {skill_code}")
    print(f"[a5 publish] bundle = {pub.DEFAULT_BUNDLE_ROOT} "
          f"(ecl.enabled={pkg['evidence_convergence'].get('enabled')}, "
          f"max_total_timeout_s={pkg['evidence_convergence'].get('verifier', {}).get('max_total_timeout_s')})")
    if not args.execute:
        print("[dry-run] pass --execute --dsn ... to publish.")
        return 0
    if not args.dsn:
        print("ERROR: --execute requires --dsn", file=sys.stderr)
        return 2

    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        result = pub.publish(
            conn,
            skill_code=skill_code,
            skill_name=f"A5 PPI v2 isolated {skill_code}",
            do_commit=True,
        )

    # ledger: isolated ids (cleanup target) + endpoint authorization (audit)
    manifest.append({
        "type": "publish",
        "skill_code": result["skill_code"],
        "skill_id": result["skill_id"],
        "version_id": result["version_id"],
    })
    try:
        from app.llm.registry_runtime import resolve_chat_completion_target
        tgt = resolve_chat_completion_target(task_name="general_task")
        actual = {"model": tgt.model_name, "api_base": tgt.api_base, "registry_mode": tgt.registry_mode}
    except Exception as exc:  # noqa: BLE001
        actual = {"error": str(exc)}
    manifest.append({
        "type": "endpoint_authorization",
        "confirmed_at": "2026-06-15",
        "provider": "chocwell",
        "base_url": "https://aiapi.chocwell.com/v1",
        "source": "user confirmation: callable endpoints are safe / OK to send de-identified clinical data",
        "resolved": actual,
    })
    print(f"[done] isolated skill published: skill_id={result['skill_id']} version_id={result['version_id']}")
    print(f"[done] manifest updated; endpoint resolved = {actual}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
