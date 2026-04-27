#!/usr/bin/env python3
"""V2 declarative runner — real-fixture A/B acceptance harness.

This is the §2.1.4 acceptance script: runs the SAME case fixture through the
V1 hardcoded path AND the V2 declarative path for the three sample skills
(pharma_analysis / pharma_education / chart_qc), compares the two payloads
via app.skills_runtime.ab_compare.compare_runtime_payloads, and asserts the
expected execution_path mapping per capability.

What it does, end-to-end
------------------------
1. Runs a sample-skill freshness preflight (read-only). It does NOT call
   ensure_seed_data by default — that helper rewrites shared seed assets
   (kb_documents / retrieval_chunks / chart_qc rule collections) and has
   been observed to leave the same fixture's V1 phase blocked on the very
   next run. Default mode just verifies invariants and bails with an
   actionable error if the DB has drifted:
     - the three sample skills exist (skill_code lookup)
     - each has a published version
     - the freshest published row carries skill_config.pipeline (so
       _resolve_selected_skill_snapshots will hand the V2 dispatch a
       version with a runnable pipeline_plan, not a pipeline-less draft)
   When the preflight fails, pass ``--refresh-seed-bootstrap`` once to
   re-run ensure_seed_data and re-promote the seed rows. Avoid leaving
   that flag on for repeat runs — it's the source of the V1 flakiness.

2. For phase V1:
     - V2_RUNNER_ENABLED = false (allowlists empty).
     - Inserts review_cases / review_case_files / review_runs(status='queued').
     - Calls worker._execute_review_workflow_sync(rid). The worker handles
       the V1/V2 dispatch loop per case_skill_run; with the flag off, every
       skill stays on V1.
     - Verifies all qc_run rows for the run are terminal (succeeded/failed).
     - Verifies execution_path = 'v1' for every case_skill_run.

3. For phase V2:
     - V2_RUNNER_ENABLED = true and the capability allowlist covers all three
       sample capabilities (pharma_analysis, pharma_education, chart_qc).
     - Same DB / fixture, fresh review_runs row.
     - Verifies execution_path = 'v2_declarative' for every case_skill_run.
     - On chart_qc this is the path that was previously falling back to V1
       because the freeze SQL picked a manually-published draft without
       skill_config.pipeline; the bootstrap fix landed on this branch.

4. For each capability, fetches findings + evidence + artifacts from the DB,
   builds the comparator payload, and runs compare_runtime_payloads.
   Outputs:
     - per-capability diff (missing / extra / breakdown)
     - aggregated full-fixture diff
     - run summary (run_id + execution_path per case_skill_run)
   Exit status is 0 only if every required check passes.

Usage
-----
    PYTHONPATH=backend backend/.venv/bin/python \
        backend/scripts/run_v2_fixture_ab_acceptance.py \
        --file-id <uploaded-file-id> \
        [--report-path /tmp/yxdp2-v2-fixture-ab.json] \
        [--refresh-seed-bootstrap]    # only on dirty dev DB

Required environment
--------------------
- A real PostgreSQL accessible via PG_DSN.
- Qdrant (RETRIEVAL_STACK=pg_qdrant) up.
- An LLM endpoint OR LLM_MOCK_MODE=true (mock mode is acceptable for the
  comparator since the keys are deterministic across V1/V2; a passing run
  with mock LLM does NOT prove product equivalence under real models).
- The ``--file-id`` must already be uploaded and parseable. The script does
  NOT enqueue arq jobs; it drives the worker entry point synchronously, so
  Redis is not required.

Limitations
-----------
- The comparator's keys (rule_code+source+evidence_status+capability_type;
  anchor_owner_kind+source_kind+source_id+page_no; artifact_kind+block_count)
  intentionally ignore wording / chunk_id / quote_text drift. Wording-only
  divergences are out of scope for §2.1.4.
- "execution_path == 'v2_declarative' on V2 phase" is a stronger acceptance
  signal than the comparator alone — chart_qc fallback would silently pass
  the comparator while V2 wasn't actually exercised. The script asserts both.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


_SAMPLE_SKILL_CODES: tuple[tuple[str, str], ...] = (
    ("sample-case-medication-analysis-v1", "pharma_analysis"),
    ("sample-case-pharma-education-v1", "pharma_education"),
    ("sample-case-chart-qc-v1", "chart_qc"),
)


def _set_v2_env(*, enabled: bool, allow_caps: tuple[str, ...] = ()) -> None:
    """Set V2 toggle env vars and clear the cached Settings instance."""
    from app.core.config import get_settings

    os.environ["V2_RUNNER_ENABLED"] = "true" if enabled else "false"
    os.environ["V2_RUNNER_CAPABILITY_ALLOWLIST"] = ",".join(allow_caps)
    # Skill allowlist intentionally left empty — capability allowlist is enough
    # for the sample skills' three capability_types.
    os.environ["V2_RUNNER_SKILL_ALLOWLIST"] = ""
    get_settings.cache_clear()


def _resolve_sample_skill_ids(conn: Any) -> dict[str, str]:
    """Map skill_code -> skill_id for the three sample skills."""
    from app.core.database import fetch_one

    out: dict[str, str] = {}
    for skill_code, _ in _SAMPLE_SKILL_CODES:
        row = fetch_one(
            conn,
            "SELECT skill_id FROM skills WHERE skill_code = %s",
            (skill_code,),
        )
        if not row or not row.get("skill_id"):
            raise SystemExit(f"sample skill not seeded: {skill_code}")
        out[skill_code] = str(row["skill_id"])
    return out


def _preflight_sample_skill_freshness(conn: Any) -> None:
    """Read-only check that the DB is in a state V2 dispatch can use.

    Verifies, for each sample skill, that ``_resolve_selected_skill_snapshots``
    will hand the V2 dispatch a version that carries ``skill_config.pipeline``.
    If any sample skill's freshest published version has no pipeline, the V2
    runner would silently fall back to V1 for that skill — exactly the
    regression we are guarding against.

    On failure, exits with an actionable hint pointing at
    ``--refresh-seed-bootstrap``. We deliberately do NOT call
    ensure_seed_data automatically: that helper rewrites shared seed assets
    (kb_documents, retrieval_chunks, chart_qc rule collections) and has
    been observed to leave the same fixture's V1 phase blocked on the
    next run. The user opts in only when the dev DB has actually drifted.
    """
    from app.core.database import fetch_one, loads_json
    from app.services.review_service import _resolve_selected_skill_snapshots

    skill_id_by_code = _resolve_sample_skill_ids(conn)
    skill_ids = [skill_id_by_code[code] for code, _ in _SAMPLE_SKILL_CODES]
    snapshots = _resolve_selected_skill_snapshots(conn, skill_ids)
    snap_by_skill = {str(s.get("skill_id") or ""): s for s in snapshots}

    failures: list[str] = []
    for skill_code, capability in _SAMPLE_SKILL_CODES:
        skill_id = skill_id_by_code[skill_code]
        snap = snap_by_skill.get(skill_id) or {}
        version_id = str(snap.get("skill_version_id") or "").strip()
        if not version_id:
            failures.append(
                f"{skill_code} ({capability}): no published version on this DB"
            )
            continue

        version_row = fetch_one(
            conn,
            """
            SELECT skill_version_id, skill_config_json, release_note
              FROM skill_versions
             WHERE skill_version_id = %s
            """,
            (version_id,),
        ) or {}
        skill_config = loads_json(version_row.get("skill_config_json"), {}) or {}
        if not isinstance(skill_config, dict):
            skill_config = {}
        pipeline = skill_config.get("pipeline")
        has_pipeline = isinstance(pipeline, list) and len(pipeline) > 0
        if not has_pipeline:
            failures.append(
                f"{skill_code} ({capability}): freshest published version "
                f"{version_id} has no skill_config.pipeline — V2 dispatch "
                f"would fall back to V1 (release_note="
                f"{version_row.get('release_note')!r})"
            )

    if failures:
        msg = (
            "Sample-skill freshness preflight failed — V2 acceptance cannot run "
            "deterministically against this DB:\n  - "
            + "\n  - ".join(failures)
            + "\n\nRe-seed the sample skills once with "
              "--refresh-seed-bootstrap, then re-run without that flag."
        )
        raise SystemExit(msg)


def _verify_file_exists(conn: Any, file_id: str) -> dict[str, Any]:
    from app.core.database import fetch_one

    row = fetch_one(
        conn,
        "SELECT file_id, original_name FROM files WHERE file_id = %s",
        (file_id,),
    )
    if not row:
        raise SystemExit(
            f"file_id={file_id} not found in files table — upload it first via the UI / API"
        )
    return dict(row)


def _warm_pdf_parser(file_id: str) -> tuple[int, str]:
    """Pre-warm parse_pdf_routed on the fixture before any A/B phase runs.

    Why this matters
    ----------------
    parse_pdf_routed (docling_parser.parse_document) picks among docling /
    text_layer / ocrmypdf / paddleocr based on _char_count thresholds.
    On a cold process the first parse can land in the "success_ocrmypdf"
    branch (text_layer + ocrmypdf only), and subsequent parses — once
    docling's lazy state is warm — land in "success_docling_ocrmypdf",
    producing different text length for the same file. We measured 127
    chars cold vs 111 chars warm on the standard A/B fixture (a 938-byte
    smoke PDF), traced via:

        $ # fresh process each time
        $ for i in 1 2 3; do python -c "parse_pdf_routed(...)"; done
        process 1: len=127 status=success_ocrmypdf
        process 2: len=111 status=success_docling_ocrmypdf
        process 3: len=111 status=success_docling_ocrmypdf

    Because the harness runs V1 first and V2 second within the same
    process, V1 saw the cold result and V2 saw the warm result — leading
    to V1's extract_patient_facts producing real medications/diagnoses
    while V2's produced empty lists, and the comparator catching the
    diff as a "regression". The actual cause is parser warm-up, not V2.

    What this does
    --------------
    Calls parse_pdf_routed once on the fixture and discards the result.
    Both A/B phases then see the warm-state output and produce
    deterministic patient_facts. We use ``parse_strategy='legacy'`` and
    ``vlm_page_limit_mode='truncate'`` so the warm-up exercises the
    exact same code path the workflow's parse_pdf node will hit.

    Returns the (text_length, parse_status) of the warm-up parse so the
    caller can record it for diagnostics.
    """
    from app.parsing.pdf_router import parse_pdf_routed
    from app.core.database import get_conn, fetch_one
    from app.core.storage import FileResolverError, require_local_path

    # Mirror what the workflow's parse_pdf node does: it builds a file_item
    # row and hands it to require_local_path, which is storage_key-first,
    # strict-mode aware, and falls back to legacy ``stored_path`` only when
    # the resolver allows it. Hand-rolling Path(stored_path) here would
    # disagree with the workflow on storage_backend != local rows, on rows
    # where storage_key is the source of truth, and under
    # FILE_RESOLVER_MODE_STRICT — meaning the warm-up could parse a
    # different file than the workflow ends up parsing.
    with get_conn() as conn:
        row = fetch_one(
            conn,
            """
            SELECT file_id, storage_backend, storage_key, stored_path, original_name
              FROM files WHERE file_id = %s
            """,
            (file_id,),
        )
    if not row:
        raise SystemExit(f"file_id={file_id} not found for parser warm-up")
    try:
        path = require_local_path(dict(row))
    except FileResolverError as exc:
        raise SystemExit(
            f"parser warm-up: require_local_path failed for file_id={file_id}: {exc}"
        )
    if not path.exists():
        raise SystemExit(
            f"parser warm-up: resolved path {path} for file_id={file_id} "
            f"does not exist (storage_key={row.get('storage_key')!r})"
        )

    # Three consecutive parses: the first transitions the process from
    # cold to warm (this is the call we deliberately throw away — its
    # output may be the cold-only "success_ocrmypdf" branch). The second
    # and third confirm the warm output is stable; if they ever differ,
    # the V1 and V2 phases would still see different text and the
    # comparator would catch a phantom "regression". Bail loudly so a
    # future parser change can't sneak nondeterminism back in.
    parse_pdf_routed(path, parse_strategy="legacy", vlm_page_limit_mode="truncate")
    warm_a = parse_pdf_routed(path, parse_strategy="legacy", vlm_page_limit_mode="truncate")
    warm_b = parse_pdf_routed(path, parse_strategy="legacy", vlm_page_limit_mode="truncate")
    if warm_a.text != warm_b.text or warm_a.parse_status != warm_b.parse_status:
        raise SystemExit(
            "PDF parser non-determinism persists after warm-up:\n"
            f"  warm_a len={len(warm_a.text)} status={warm_a.parse_status}\n"
            f"  warm_b len={len(warm_b.text)} status={warm_b.parse_status}\n"
            "Investigate parse_pdf_routed before treating A/B failures as "
            "V2 regressions."
        )
    return len(warm_b.text), warm_b.parse_status


def _create_review_run(
    conn: Any,
    *,
    file_id: str,
    skill_ids: list[str],
    user_id: str = "system",
) -> str:
    """Insert review_cases / review_case_files / review_runs (status='queued').

    Builds the same shape that create_review_async writes, minus the arq
    enqueue. The worker entry point claims the row and runs through the
    V1/V2 dispatch loop. We avoid the create_review_async path because its
    fallback (when enqueue fails) is run_engine_workflow — the V1-only
    single-skill path that bypasses worker.py's case_skill_run dispatch.
    """
    from app.core.database import dumps_json, execute, utc_now_iso
    from app.services.review_service import (
        _resolve_selected_skill_snapshots,
        _apply_engine_routing,
    )
    from app.services.bootstrap import (
        SEED_MEDICATION_ANALYSIS_REVIEW_TYPE,
        SEED_PHARMA_EDUCATION_REVIEW_TYPE,
        SEED_CHART_QC_REVIEW_TYPE,
    )

    review_types = sorted(
        {
            SEED_MEDICATION_ANALYSIS_REVIEW_TYPE,
            SEED_PHARMA_EDUCATION_REVIEW_TYPE,
            SEED_CHART_QC_REVIEW_TYPE,
        }
    )
    snapshots = _resolve_selected_skill_snapshots(conn, skill_ids)
    for snap in snapshots:
        if not snap.get("skill_version_id"):
            raise SystemExit(
                f"skill_id={snap.get('skill_id')} has no published version on this DB"
            )

    engine_profile = _apply_engine_routing(conn, skill_ids, review_types)

    now = utc_now_iso()
    case_id = str(uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO review_cases(
          case_id, case_name, patient_id_masked, source_type, visit_date,
          patient_context_json, owner_user_id, department_id, case_status,
          case_version, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            case_id,
            "v2-fixture-ab-acceptance",
            "ab-anon",
            "other",
            None,
            dumps_json({}),
            user_id,
            None,
            "active",
            1,
            now,
        ),
    )
    execute(
        conn,
        """
        INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (str(uuid.uuid4()), case_id, file_id, 1, now),
    )

    run_id = str(uuid.uuid4())
    runtime_options: dict[str, Any] = {
        "strict_mode": True,
        "evidence_detail_level": "full",
        "allow_insufficient_judgement": True,
        "allow_case_only": False,
        "strict_high_risk_gate": True,
        "cross_bucket_dedup": True,
        "selected_skill_ids": skill_ids,
        "_user_id": user_id,
        "_accessible_kb_doc_ids": [],
        "_parse_strategy": "default",
    }

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json,
          runner_scope, primary_skill_id, status, final_outcome, runtime_options_json,
          engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(review_types),
            dumps_json(skill_ids),
            dumps_json(snapshots),
            "case",
            None,
            "queued",
            "normal",
            dumps_json(runtime_options),
            engine_profile,
            1,
            user_id,
            "user",
            now,
        ),
    )
    conn.commit()
    return run_id


def _drive_workflow_sync(run_id: str) -> dict[str, Any]:
    """Run the worker's sync entry point (no arq, no Redis)."""
    from app.worker import _execute_review_workflow_sync

    return _execute_review_workflow_sync(run_id)


def _wait_for_terminal_qc_runs(conn: Any, run_id: str) -> list[dict[str, Any]]:
    """``_execute_review_workflow_sync`` returns only after marking each
    case_skill_run terminal, but verify in DB before reading findings.

    Reading findings before all qc_run rows are terminal would risk a partial
    payload that doesn't match reality. We do not poll: the worker call is
    synchronous and rows are committed before it returns; this helper only
    asserts the contract.
    """
    from app.core.database import fetch_all
    from app.skill_runtime.orchestrator import TERMINAL_CASE_SKILL_RUN_STATUSES

    rows = fetch_all(
        conn,
        """
        SELECT qc_run_id AS case_skill_run_id, skill_id, capability_type,
               status, execution_path, error_text
          FROM qc_run
         WHERE review_run_id = %s
         ORDER BY sequence_no ASC, attempt_no DESC
        """,
        (run_id,),
    )
    rows = [dict(r) for r in rows]
    pending = [r for r in rows if str(r.get("status") or "") not in TERMINAL_CASE_SKILL_RUN_STATUSES]
    if pending:
        raise SystemExit(
            f"run_id={run_id} has non-terminal qc_run rows after sync execution: "
            f"{[r['case_skill_run_id'] for r in pending]}"
        )
    return rows


def _fetch_findings_for_run(conn: Any, run_id: str) -> list[dict[str, Any]]:
    from app.core.database import fetch_all, loads_json

    rows = fetch_all(
        conn,
        """
        SELECT f.finding_id, f.run_id, f.finding_type, f.risk_level,
               f.confidence_score, f.evidence_status, f.source, f.severity,
               f.title, f.payload_json, f.case_skill_run_id, f.capability_type,
               qc.skill_id
          FROM findings f
          LEFT JOIN qc_run qc ON qc.qc_run_id = f.case_skill_run_id
         WHERE f.run_id = %s
         ORDER BY f.case_skill_run_id ASC, f.finding_id ASC
        """,
        (run_id,),
    )
    parsed: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        # ab_compare._finding_key reads from row['payload'] (a dict), not
        # from the raw payload_json column. Without parsing here, every
        # rule key inside payload_json (rule_code / rule_id / checkpoint_id)
        # is invisible to the comparator and chart_qc's V2 blocked findings
        # collapse to a single ('', 'llm', 'blocked', 'chart_qc') bucket.
        # Parse once and surface payload as a dict so per-rule diffs render.
        payload = loads_json(item.get("payload_json"), {}) or {}
        if not isinstance(payload, dict):
            payload = {}
        item["payload"] = payload
        # Promote the rule identifier to the row top-level so a downstream
        # consumer that re-keys (for example, JSON dumps that lose nested
        # structure) still has it. Mirrors the V1 hardcoded-row shape.
        if not item.get("rule_code") and payload.get("rule_code"):
            item["rule_code"] = payload.get("rule_code")
        if not item.get("rule_id") and payload.get("rule_id"):
            item["rule_id"] = payload.get("rule_id")
        parsed.append(item)
    return parsed


def _fetch_evidence_for_findings(conn: Any, finding_ids: list[str]) -> list[dict[str, Any]]:
    from app.core.database import fetch_all

    if not finding_ids:
        return []
    placeholders = ",".join(["%s"] * len(finding_ids))
    rows = fetch_all(
        conn,
        f"""
        SELECT evidence_id, finding_id, doc_title, page_no, source_kind,
               source_id, source_chunk_id, kb_chunk_id, anchor_owner_kind,
               anchor_owner_id
          FROM evidence_links
         WHERE finding_id IN ({placeholders})
         ORDER BY finding_id ASC, evidence_id ASC
        """,
        tuple(finding_ids),
    )
    return [dict(r) for r in rows]


def _fetch_artifacts_for_run(conn: Any, run_id: str) -> list[dict[str, Any]]:
    from app.core.database import fetch_all, loads_json

    rows = fetch_all(
        conn,
        """
        SELECT a.artifact_id, a.case_skill_run_id, a.artifact_kind,
               a.template_id, a.title, a.content_json, qc.capability_type,
               qc.skill_id
          FROM review_artifact a
          LEFT JOIN qc_run qc ON qc.qc_run_id = a.case_skill_run_id
         WHERE a.review_run_id = %s
         ORDER BY a.case_skill_run_id ASC, a.artifact_id ASC
        """,
        (run_id,),
    )
    parsed: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["content"] = loads_json(item.pop("content_json", None), {})
        parsed.append(item)
    return parsed


def _build_payload_for_capability(
    findings: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    artifacts: list[dict[str, Any]],
    *,
    cap_filter: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Shape findings/evidence/artifacts into the dict ab_compare expects.

    Filters by capability_type when ``cap_filter`` is provided so the
    comparator can isolate per-capability drift.
    """
    if cap_filter:
        cap_set = set(cap_filter)
        findings = [
            f for f in findings if str(f.get("capability_type") or "") in cap_set
        ]
        artifacts = [
            a for a in artifacts if str(a.get("capability_type") or "") in cap_set
        ]
    finding_ids = {str(f.get("finding_id") or "") for f in findings}
    evidence_filtered = [
        e for e in evidence if str(e.get("finding_id") or "") in finding_ids
    ]

    breakdown: Counter[str] = Counter()
    for row in findings:
        key = str(row.get("evidence_status") or "")
        if key:
            breakdown[key] += 1

    return {
        "findings": findings,
        "evidence": evidence_filtered,
        "artifacts": artifacts,
        "evidence_status_breakdown": dict(breakdown),
    }


def _phase_run(
    *,
    phase_name: str,
    enable_v2: bool,
    allow_caps: tuple[str, ...],
    file_id: str,
    skill_ids: list[str],
) -> dict[str, Any]:
    """Run one A/B phase end-to-end and return the collected payload."""
    from app.core.database import get_conn

    _set_v2_env(enabled=enable_v2, allow_caps=allow_caps)

    with get_conn() as conn:
        run_id = _create_review_run(conn, file_id=file_id, skill_ids=skill_ids)

    print(f"[{phase_name}] running review_run_id={run_id} ...", flush=True)
    result = _drive_workflow_sync(run_id)
    print(f"[{phase_name}] worker returned status={result.get('status')}", flush=True)

    with get_conn() as conn:
        case_skill_runs = _wait_for_terminal_qc_runs(conn, run_id)
        findings = _fetch_findings_for_run(conn, run_id)
        evidence = _fetch_evidence_for_findings(
            conn, [str(f.get("finding_id") or "") for f in findings if f.get("finding_id")]
        )
        artifacts = _fetch_artifacts_for_run(conn, run_id)

    findings_with_evidence = []
    by_finding: dict[str, list[dict[str, Any]]] = {}
    for ev in evidence:
        by_finding.setdefault(str(ev.get("finding_id") or ""), []).append(ev)
    for f in findings:
        copy = dict(f)
        copy["evidence"] = by_finding.get(str(f.get("finding_id") or ""), [])
        findings_with_evidence.append(copy)

    return {
        "run_id": run_id,
        "case_skill_runs": case_skill_runs,
        "findings": findings_with_evidence,
        "evidence": evidence,
        "artifacts": artifacts,
    }


def _comparator_dump(cmp_obj: Any, *, caps: tuple[str, ...] | None,
                     baseline_payload: dict[str, Any], candidate_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "caps": list(caps) if caps else None,
        "baseline_counts": {
            "findings": len(baseline_payload.get("findings") or []),
            "evidence": len(baseline_payload.get("evidence") or []),
            "artifacts": len(baseline_payload.get("artifacts") or []),
            "breakdown": baseline_payload.get("evidence_status_breakdown") or {},
        },
        "candidate_counts": {
            "findings": len(candidate_payload.get("findings") or []),
            "evidence": len(candidate_payload.get("evidence") or []),
            "artifacts": len(candidate_payload.get("artifacts") or []),
            "breakdown": candidate_payload.get("evidence_status_breakdown") or {},
        },
        "is_equivalent": cmp_obj.is_equivalent,
        "missing_findings": [list(k) for k in cmp_obj.missing_findings],
        "extra_findings": [list(k) for k in cmp_obj.extra_findings],
        "missing_evidence": [list(k) for k in cmp_obj.missing_evidence],
        "extra_evidence": [list(k) for k in cmp_obj.extra_evidence],
        "missing_artifacts": [list(k) for k in cmp_obj.missing_artifacts],
        "extra_artifacts": [list(k) for k in cmp_obj.extra_artifacts],
    }


def _exec_path_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "capability_type": str(r.get("capability_type") or ""),
            "status": str(r.get("status") or ""),
            "execution_path": str(r.get("execution_path") or ""),
            "error_text": r.get("error_text"),
        }
        for r in rows
    ]


def _run_one_ab_round(
    *,
    file_id: str,
    skill_ids: list[str],
    allow_caps: tuple[str, ...],
    expected_caps: set[str],
    round_label: str,
) -> tuple[dict[str, Any], list[str]]:
    """Run one V1+V2 phase pair and return (report, failures).

    Pure function: no argparse, no preflight, no bootstrap. The caller
    is responsible for warm-up + preflight before invoking this.
    """
    from app.skills_runtime.ab_compare import compare_runtime_payloads

    v1_phase = _phase_run(
        phase_name=f"{round_label}/V1",
        enable_v2=False,
        allow_caps=(),
        file_id=file_id,
        skill_ids=skill_ids,
    )
    v2_phase = _phase_run(
        phase_name=f"{round_label}/V2",
        enable_v2=True,
        allow_caps=allow_caps,
        file_id=file_id,
        skill_ids=skill_ids,
    )

    full_v1 = _build_payload_for_capability(v1_phase["findings"], v1_phase["evidence"], v1_phase["artifacts"])
    full_v2 = _build_payload_for_capability(v2_phase["findings"], v2_phase["evidence"], v2_phase["artifacts"])

    per_cap: dict[str, dict[str, Any]] = {}
    for _, cap in _SAMPLE_SKILL_CODES:
        v1_cap = _build_payload_for_capability(
            v1_phase["findings"], v1_phase["evidence"], v1_phase["artifacts"], cap_filter=(cap,)
        )
        v2_cap = _build_payload_for_capability(
            v2_phase["findings"], v2_phase["evidence"], v2_phase["artifacts"], cap_filter=(cap,)
        )
        cmp_cap = compare_runtime_payloads(v1_cap, v2_cap)
        per_cap[cap] = _comparator_dump(cmp_cap, caps=(cap,), baseline_payload=v1_cap, candidate_payload=v2_cap)

    cmp_full = compare_runtime_payloads(full_v1, full_v2)
    full_dump = _comparator_dump(cmp_full, caps=None, baseline_payload=full_v1, candidate_payload=full_v2)

    v1_summary = _exec_path_summary(v1_phase["case_skill_runs"])
    v2_summary = _exec_path_summary(v2_phase["case_skill_runs"])

    report = {
        "round": round_label,
        "file_id": file_id,
        "v1_run_id": v1_phase["run_id"],
        "v2_run_id": v2_phase["run_id"],
        "full": full_dump,
        "per_capability": per_cap,
        "runs": {"v1": v1_summary, "v2": v2_summary},
    }

    failures: list[str] = []

    v1_caps = {row["capability_type"] for row in v1_summary}
    v2_caps = {row["capability_type"] for row in v2_summary}
    if v1_caps != expected_caps:
        failures.append(f"V1 phase missing capabilities: expected={expected_caps} got={v1_caps}")
    if v2_caps != expected_caps:
        failures.append(f"V2 phase missing capabilities: expected={expected_caps} got={v2_caps}")

    terminal_statuses = {"succeeded", "failed", "cancelled"}

    for row in v1_summary:
        if row["execution_path"] != "v1":
            failures.append(
                f"V1 phase capability={row['capability_type']} "
                f"expected execution_path='v1', got '{row['execution_path']}'"
            )
        if row["status"] not in terminal_statuses:
            failures.append(
                f"V1 phase capability={row['capability_type']} did not reach terminal: "
                f"status={row['status']!r}"
            )

    for row in v2_summary:
        if row["execution_path"] != "v2_declarative":
            failures.append(
                f"V2 phase capability={row['capability_type']} "
                f"expected execution_path='v2_declarative', got '{row['execution_path']}' "
                f"(error_text={row['error_text']!r})"
            )
        if row["status"] not in terminal_statuses:
            failures.append(
                f"V2 phase capability={row['capability_type']} did not reach terminal: "
                f"status={row['status']!r}"
            )

    v1_status_by_cap = {row["capability_type"]: row["status"] for row in v1_summary}
    v2_status_by_cap = {row["capability_type"]: row["status"] for row in v2_summary}
    for cap in expected_caps:
        v1_st = v1_status_by_cap.get(cap)
        v2_st = v2_status_by_cap.get(cap)
        if v1_st != v2_st:
            failures.append(
                f"capability={cap} status diverged: V1={v1_st!r} V2={v2_st!r}"
            )

    if not cmp_full.is_equivalent:
        failures.append("comparator full-fixture diff is non-empty; see 'full' section")

    for cap, dump in per_cap.items():
        if not dump["is_equivalent"]:
            failures.append(f"comparator per-capability diff non-empty for {cap}")

    return report, failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Real-fixture A/B acceptance for V2 declarative runner. Creates two "
            "review_runs from the same uploaded file: one with V2_RUNNER_ENABLED=false "
            "(baseline) and one with V2_RUNNER_ENABLED=true and the three sample "
            "capabilities allowlisted (candidate). Compares outputs and asserts the "
            "candidate routed every sample skill through v2_declarative."
        )
    )
    parser.add_argument(
        "--file-id",
        required=True,
        help="file_id of an already-uploaded PDF that the seed sample skills can run on",
    )
    parser.add_argument(
        "--report-path",
        default=str(Path(BACKEND_DIR).parent / "tmp" / "v2_fixture_ab_report.json"),
        help=(
            "Where to write the diff JSON report. With --repeat > 1 each round "
            "writes to <stem>.round-N<suffix> and a top-level <stem>.summary.json "
            "is also written. Default: <repo>/tmp/v2_fixture_ab_report.json"
        ),
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help=(
            "Run the A/B comparison this many consecutive rounds against the same "
            "fixture. The harness only counts as PASSED if every round passes. "
            "Use --repeat 3 (or higher) when promoting changes that should "
            "stabilize V1/V2 parity."
        ),
    )
    parser.add_argument(
        "--refresh-seed-bootstrap",
        action="store_true",
        help=(
            "Run ensure_seed_data before the A/B phases to re-promote the "
            "sample skill seed rows. Use ONLY when the freshness preflight "
            "fails (dirty dev DB where someone published a custom draft on "
            "top of a sample skill). Off by default because ensure_seed_data "
            "rewrites shared seed assets (kb_documents / retrieval_chunks / "
            "chart_qc rule collections) and can leave the same fixture's V1 "
            "phase blocked on the immediate next run."
        ),
    )
    parser.add_argument(
        "--skip-bootstrap",
        action="store_true",
        help=argparse.SUPPRESS,  # deprecated alias for the new default
    )
    args = parser.parse_args()

    if args.skip_bootstrap and not args.refresh_seed_bootstrap:
        print(
            "[deprecated] --skip-bootstrap is now the default; flag ignored. "
            "Use --refresh-seed-bootstrap to explicitly re-seed.",
            flush=True,
        )
    if args.repeat < 1:
        raise SystemExit("--repeat must be >= 1")

    from app.core.database import get_conn, init_db
    from app.services.bootstrap import ensure_seed_data

    init_db()

    if args.refresh_seed_bootstrap:
        print("[preflight] running ensure_seed_data (--refresh-seed-bootstrap)", flush=True)
        with get_conn() as conn:
            ensure_seed_data(conn, ensure_retrieval_schema=False)
            conn.commit()

    with get_conn() as conn:
        _verify_file_exists(conn, args.file_id)
        _preflight_sample_skill_freshness(conn)
        skill_id_by_code = _resolve_sample_skill_ids(conn)

    # Pre-warm the PDF parser so V1's first parse and V2's second parse
    # both observe the same warm-state output. Without this the docling
    # cold/warm transition (success_ocrmypdf vs success_docling_ocrmypdf)
    # can hand V1 and V2 different parsed_text and the comparator catches
    # a phantom regression that's actually a parser warm-up artifact.
    print(f"[preflight] warming PDF parser on file_id={args.file_id} ...", flush=True)
    warm_len, warm_status = _warm_pdf_parser(args.file_id)
    print(f"[preflight] parser warm: text_len={warm_len} status={warm_status}", flush=True)

    skill_ids = [skill_id_by_code[code] for code, _ in _SAMPLE_SKILL_CODES]
    allow_caps = tuple(cap for _, cap in _SAMPLE_SKILL_CODES)
    expected_caps = {cap for _, cap in _SAMPLE_SKILL_CODES}

    base_report_path = Path(args.report_path)
    base_report_path.parent.mkdir(parents=True, exist_ok=True)

    rounds: list[dict[str, Any]] = []
    overall_failures: list[tuple[int, list[str]]] = []

    for round_no in range(1, args.repeat + 1):
        label = f"round-{round_no}/{args.repeat}"
        print(f"\n=== {label} ===", flush=True)
        report, failures = _run_one_ab_round(
            file_id=args.file_id,
            skill_ids=skill_ids,
            allow_caps=allow_caps,
            expected_caps=expected_caps,
            round_label=label,
        )
        rounds.append(report)

        # Per-round JSON: <stem>.round-N<suffix> when repeat > 1; otherwise
        # write to the bare report path (back-compat with single-shot use).
        if args.repeat == 1:
            round_path = base_report_path
        else:
            round_path = base_report_path.with_name(
                f"{base_report_path.stem}.round-{round_no}{base_report_path.suffix}"
            )
        round_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  → wrote {round_path}", flush=True)
        v1_line = ", ".join(
            f"{x['capability_type']}={x['status']}({x['execution_path']})"
            for x in report["runs"]["v1"]
        )
        v2_line = ", ".join(
            f"{x['capability_type']}={x['status']}({x['execution_path']})"
            for x in report["runs"]["v2"]
        )
        print(f"  V1: {v1_line}", flush=True)
        print(f"  V2: {v2_line}", flush=True)
        if failures:
            overall_failures.append((round_no, failures))
            print(f"  ROUND {round_no} FAILED:", flush=True)
            for issue in failures:
                print(f"    - {issue}", flush=True)
        else:
            print(f"  ROUND {round_no} PASSED", flush=True)

    # Aggregated summary so callers can see at-a-glance which rounds
    # passed/failed without diffing per-round JSON files.
    summary = {
        "file_id": args.file_id,
        "repeat": args.repeat,
        "warm_text_len": warm_len,
        "warm_parse_status": warm_status,
        "rounds": [
            {
                "round": r["round"],
                "v1_run_id": r["v1_run_id"],
                "v2_run_id": r["v2_run_id"],
                "v1_status": [
                    {"capability_type": x["capability_type"], "status": x["status"], "execution_path": x["execution_path"]}
                    for x in r["runs"]["v1"]
                ],
                "v2_status": [
                    {"capability_type": x["capability_type"], "status": x["status"], "execution_path": x["execution_path"]}
                    for x in r["runs"]["v2"]
                ],
                "is_equivalent_full": r["full"]["is_equivalent"],
                "is_equivalent_per_cap": {c: d["is_equivalent"] for c, d in r["per_capability"].items()},
            }
            for r in rounds
        ],
        "passed_rounds": [
            r["round"]
            for idx, r in enumerate(rounds, start=1)
            if not any(fr == idx for fr, _ in overall_failures)
        ],
        "failed_rounds": [{"round": fr, "failures": fs} for fr, fs in overall_failures],
    }
    summary_path = base_report_path.with_name(f"{base_report_path.stem}.summary{base_report_path.suffix}")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n→ wrote summary {summary_path}", flush=True)

    if overall_failures:
        print(f"\nACCEPTANCE FAILED across {len(overall_failures)}/{args.repeat} round(s)")
        for rno, fs in overall_failures:
            print(f"  round {rno}:")
            for issue in fs:
                print(f"    - {issue}")
        return 1

    print(f"\nACCEPTANCE PASSED across {args.repeat}/{args.repeat} rounds")
    for r in rounds:
        v2_paths = ", ".join(f"{x['capability_type']}->{x['execution_path']}" for x in r["runs"]["v2"])
        print(f"  {r['round']}: V1 run={r['v1_run_id']} | V2 run={r['v2_run_id']} | V2 routing: {v2_paths}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
