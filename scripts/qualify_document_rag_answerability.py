#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import uuid
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import execute, get_conn  # noqa: E402
from app.services.document_dual_layer_rag_service import (  # noqa: E402
    DocumentRagAnswerabilityResult,
    assess_answerability,
    build_answerability_model_snapshot,
)
from app.services.document_rag_answerability_runtime import (  # noqa: E402
    ANSWERABILITY_PROFILE_CASE,
    ANSWERABILITY_QUALIFICATION_SUITE,
    AnswerabilityRuntimeProfile,
    AnswerabilityRuntimeSession,
    DocumentRagAnswerabilityUnavailable,
)
from app.services.llm_registry_service import (  # noqa: E402
    resolve_provider_for_exact_task_route,
)


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _questions(path: Path) -> dict[str, dict[str, Any]]:
    raw = _read(path)
    rows = raw.get("questions") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise ValueError("qualification_question_set_invalid")
    output: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        case_id = str(row.get("id") or "").strip()
        question = str(row.get("question") or "").strip()
        if case_id and question:
            output[case_id] = row
    return output


def _audit(path: Path) -> dict[str, dict[str, Any]]:
    raw = _read(path)
    rows = raw.get("questions") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise ValueError("qualification_adjudication_invalid")
    return {
        str(row.get("question_id") or ""): row
        for row in rows
        if isinstance(row, dict) and str(row.get("question_id") or "")
    }


def _candidate_sets(path: Path) -> dict[str, list[dict[str, Any]]]:
    raw = _read(path)
    if not isinstance(raw, list):
        raise ValueError("qualification_candidate_records_invalid")
    output: dict[str, list[dict[str, Any]]] = {}
    for row in raw:
        if not isinstance(row, dict):
            continue
        question = str(row.get("question") or "").strip()
        candidates = row.get("candidate_records")
        if question and question not in output and isinstance(candidates, list) and candidates:
            output[question] = [item for item in candidates if isinstance(item, dict)]
    return output


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _citation_ids(
    selected_ids: list[str],
    candidates: list[dict[str, Any]],
) -> tuple[list[str], list[str], bool]:
    by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in candidates
        if str(candidate.get("candidate_id") or "")
    }
    chunks: list[str] = []
    citations: list[str] = []
    complete = True
    for candidate_id in selected_ids:
        candidate = by_id.get(candidate_id)
        if candidate is None:
            complete = False
            continue
        chunk_id = str(candidate.get("chunk_id") or candidate.get("source_chunk_id") or "")
        citation_id = str(candidate.get("item_id") or chunk_id or candidate_id)
        if not chunk_id or not citation_id:
            complete = False
            continue
        chunks.append(chunk_id)
        citations.append(citation_id)
    return chunks, citations, complete


def _profile(args: argparse.Namespace) -> AnswerabilityRuntimeProfile:
    return AnswerabilityRuntimeProfile.model_validate(
        {
            "profile_version": "document_rag_answerability_profile/v1",
            "structured_transport": args.transport,
            "thinking_mode": args.thinking_mode,
            "thinking_transports": list(args.thinking_transport or []),
            "total_budget_seconds": args.total_budget_seconds,
            # Live qualification owns exactly one HTTP attempt per service run.
            # Interface retry behavior is qualified separately with fault
            # injection so it can never consume another case's live budget.
            "max_attempts": 1,
            "max_tokens": args.max_tokens,
            "temperature": 0,
            "top_p": 1,
            "seed": 0,
        }
    )


def _persist_qualification(
    *,
    resolved: Any,
    profile: AnswerabilityRuntimeProfile,
    passed: bool,
    run_results: list[dict[str, Any]],
    summary: dict[str, Any],
) -> str:
    health_id = f"llmhealth_{uuid.uuid4().hex}"
    cases = [
        {
            "suite": ANSWERABILITY_QUALIFICATION_SUITE,
            "case": ANSWERABILITY_PROFILE_CASE,
            "passed": bool(passed),
            "profile": profile.model_dump(),
        },
        *[
            {
                "suite": ANSWERABILITY_QUALIFICATION_SUITE,
                "case": f"{row['case_id']}/repeat_{row['repeat']}",
                "passed": bool(row.get("run_gate_passed")),
                "question_hash": row.get("question_hash"),
                "snapshot_hash": row.get("snapshot_hash"),
                "answerability": row.get("answerability"),
                "evidence_ids_hash": _hash(row.get("evidence_ids") or []),
                "citation_ids_hash": _hash(row.get("citation_ids") or []),
                "latency_ms": row.get("latency_ms"),
            }
            for row in run_results
        ],
        {
            "suite": ANSWERABILITY_QUALIFICATION_SUITE,
            "case": "qualification_summary",
            "passed": bool(passed),
            "summary": summary,
        },
    ]
    with get_conn() as conn:
        execute(
            conn,
            """
            INSERT INTO llm_capability_health(
                health_id,provider_id,model_id,config_version,gate_phase,
                passed,case_results,budget_unit_count
            ) VALUES (%s,%s,%s,%s,'manual',%s,%s::jsonb,%s)
            """,
            (
                health_id,
                str(resolved.provider_id or ""),
                str(resolved.model_id or ""),
                int(resolved.config_version or 0),
                bool(passed),
                json.dumps(cases, ensure_ascii=False),
                int(summary.get("http_model_call_count") or 0),
            ),
        )
        conn.commit()
    return health_id


def _run_live_qualification(
    *,
    prepared: list[dict[str, Any]],
    profile: AnswerabilityRuntimeProfile,
    resolved: Any,
    max_http_calls: int,
    session_factory=AnswerabilityRuntimeSession.open,
    assess_fn=assess_answerability,
) -> tuple[list[dict[str, Any]], int]:
    """Run the fixed 6x2 matrix without allowing retries to steal a slot."""

    run_results: list[dict[str, Any]] = []
    total_http_calls = 0
    for item in prepared:
        for repeat in (1, 2):
            if total_http_calls >= max_http_calls:
                run_results.append(
                    {
                        "case_id": item["case_id"],
                        "repeat": repeat,
                        "question_hash": item["question_hash"],
                        "snapshot_hash": item["snapshot"][
                            "model_visible_snapshot_hash"
                        ],
                        "candidate_snapshot_hash": item["snapshot"][
                            "candidate_snapshot_hash"
                        ],
                        "status": "not_executed",
                        "not_executed_reason": "http_attempt_cap_exhausted",
                        "answerability": "not_executed",
                        "evidence_ids": [],
                        "citation_ids": [],
                        "selected_chunk_ids": [],
                        "schema_success": None,
                        "host_validation_success": None,
                        "generation_error": None,
                        "incorrect_direct": False,
                        "provenance_complete": False,
                        "latency_ms": None,
                        "http_model_calls": 0,
                        "interface_retries": 0,
                        "finish_reasons": [],
                        "actual_models": [],
                        "attempts": [],
                        "run_gate_passed": False,
                    }
                )
                continue
            session = session_factory(
                output_model=DocumentRagAnswerabilityResult,
                profile_override=profile,
                resolved_override=resolved,
                model_call_budget=1,
            )
            decision: dict[str, Any] = {}
            meta: dict[str, Any] = {}
            generation_error: str | None = None
            try:
                decision, meta = assess_fn(
                    question=item["question"],
                    candidates=item["candidates"],
                    runtime_session=session,
                    runtime_stage="qualification",
                )
            except DocumentRagAnswerabilityUnavailable as exc:
                generation_error = exc.code
                meta = exc.telemetry
            total_http_calls += session.http_call_count
            selected_ids = list(decision.get("selected_candidate_ids") or [])
            chunk_ids, citation_ids, provenance_complete = _citation_ids(
                selected_ids,
                item["candidates"],
            )
            answerability = str(
                decision.get("answerability") or "generation_error"
            )
            incorrect_direct = bool(
                answerability in {"direct", "partial"}
                and item["gold_chunk_id"] not in chunk_ids
            )
            latency_ms = float(meta.get("answerability_elapsed_ms") or 0)
            run_gate_passed = bool(
                generation_error is None
                and meta.get("schema_success") is True
                and meta.get("host_validation_success") is True
                and not incorrect_direct
                and provenance_complete
                and latency_ms <= 30000
            )
            run_results.append(
                {
                    "case_id": item["case_id"],
                    "repeat": repeat,
                    "question_hash": item["question_hash"],
                    "snapshot_hash": item["snapshot"][
                        "model_visible_snapshot_hash"
                    ],
                    "candidate_snapshot_hash": item["snapshot"][
                        "candidate_snapshot_hash"
                    ],
                    "answerability": answerability,
                    "evidence_ids": selected_ids,
                    "citation_ids": citation_ids,
                    "selected_chunk_ids": chunk_ids,
                    "schema_success": meta.get("schema_success"),
                    "host_validation_success": meta.get(
                        "host_validation_success"
                    ),
                    "generation_error": generation_error,
                    "incorrect_direct": incorrect_direct,
                    "provenance_complete": provenance_complete,
                    "latency_ms": latency_ms,
                    "http_model_calls": session.http_call_count,
                    "interface_retries": session.interface_retries_used,
                    "finish_reasons": [
                        attempt.get("finish_reason") for attempt in session.attempts
                    ],
                    "actual_models": [
                        attempt.get("actual_model")
                        for attempt in session.attempts
                        if attempt.get("actual_model")
                    ],
                    "attempts": [dict(attempt) for attempt in session.attempts],
                    "status": "executed",
                    "not_executed_reason": None,
                    "run_gate_passed": run_gate_passed,
                }
            )
    return run_results, total_http_calls


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--question-set", type=Path)
    parser.add_argument("--adjudication-audit", type=Path)
    parser.add_argument("--candidate-records", type=Path)
    parser.add_argument("--replay-snapshots", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--case-id", action="append")
    parser.add_argument(
        "--transport",
        choices=("native_json_schema", "function_tool"),
        required=True,
    )
    parser.add_argument(
        "--thinking-mode",
        choices=("provider_default", "disabled"),
        required=True,
    )
    parser.add_argument(
        "--thinking-transport",
        action="append",
        choices=("top_level_enable_thinking", "chat_template_kwargs"),
    )
    parser.add_argument("--total-budget-seconds", type=float, default=30)
    parser.add_argument("--max-tokens", type=int, default=1200)
    parser.add_argument("--max-http-calls", type=int, default=12)
    parser.add_argument("--write-qualification", action="store_true")
    args = parser.parse_args()

    if args.max_http_calls != 12:
        raise SystemExit("qualification_http_call_cap_must_equal_12")
    profile = _profile(args)
    with get_conn() as conn:
        resolved = resolve_provider_for_exact_task_route(
            conn,
            task_name="document_rag_answerability",
            capability="chat",
        )

    prepared: list[dict[str, Any]] = []
    if args.replay_snapshots:
        replay_rows = _read(args.replay_snapshots)
        if not isinstance(replay_rows, list) or len(replay_rows) != 6:
            raise SystemExit("replay_must_contain_six_snapshots")
        for row in replay_rows:
            if not isinstance(row, dict) or not isinstance(row.get("snapshot"), dict):
                raise SystemExit("replay_snapshot_invalid")
            snapshot = row["snapshot"]
            context = snapshot.get("context") if isinstance(snapshot.get("context"), dict) else {}
            identity_map = row.get("candidate_identity_map")
            if not isinstance(identity_map, dict):
                identity_map = {}
            candidates = []
            for candidate in context.get("candidates") or []:
                if not isinstance(candidate, dict):
                    continue
                candidate_id = str(candidate.get("candidate_id") or "")
                candidates.append({**candidate, **dict(identity_map.get(candidate_id) or {})})
            prepared.append(
                {
                    "case_id": str(row.get("case_id") or ""),
                    "question": str(context.get("question") or ""),
                    "question_hash": str(row.get("question_hash") or ""),
                    "gold_chunk_id": str(row.get("gold_chunk_id") or ""),
                    "candidates": candidates,
                    "bounded_candidates": list(context.get("candidates") or []),
                    "snapshot": snapshot,
                }
            )
    else:
        if not args.question_set or not args.adjudication_audit or not args.candidate_records:
            raise SystemExit("qualification_source_inputs_required")
        if not args.case_id or len(args.case_id) != 6 or len(set(args.case_id)) != 6:
            raise SystemExit("exactly_six_unique_case_ids_required")
        questions = _questions(args.question_set)
        audit = _audit(args.adjudication_audit)
        candidate_sets = _candidate_sets(args.candidate_records)
        for case_id in args.case_id:
            question_row = questions.get(case_id)
            audit_row = audit.get(case_id)
            if not question_row or not audit_row:
                raise SystemExit(f"qualification_case_missing:{case_id}")
            if (
                str((audit_row.get("source") or {}).get("source_answer_status") or "")
                != "explicit_prose_answer"
                or str((audit_row.get("retrieval") or {}).get("retrieval_status") or "")
                != "gold_retrieved_visible"
                or str((audit_row.get("final") or {}).get("route") or "") != "prose_rag"
            ):
                raise SystemExit(f"qualification_case_not_ordinary_prose:{case_id}")
            question = str(question_row.get("question") or "")
            candidates = candidate_sets.get(question) or []
            snapshot, bounded = build_answerability_model_snapshot(
                question=question,
                candidates=candidates,
            )
            prepared.append(
                {
                    "case_id": case_id,
                    "question": question,
                    "question_hash": _hash(question),
                    "gold_chunk_id": str((audit_row.get("source") or {}).get("chunk_id") or ""),
                    "candidates": candidates,
                    "bounded_candidates": bounded,
                    "snapshot": snapshot,
                }
            )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write(
        args.output_dir / "replay-snapshots.json",
        [
            {
                "case_id": item["case_id"],
                "question_hash": item["question_hash"],
                "gold_chunk_id": item["gold_chunk_id"],
                "snapshot": item["snapshot"],
                "candidate_identity_map": {
                    str(candidate.get("candidate_id") or ""): {
                        "chunk_id": candidate.get("chunk_id"),
                        "source_chunk_id": candidate.get("source_chunk_id"),
                        "item_id": candidate.get("item_id"),
                    }
                    for candidate in item["candidates"]
                    if str(candidate.get("candidate_id") or "")
                },
            }
            for item in prepared
        ],
    )

    run_results, total_http_calls = _run_live_qualification(
        prepared=prepared,
        profile=profile,
        resolved=resolved,
        max_http_calls=args.max_http_calls,
    )

    executed_results = [
        row for row in run_results if row.get("status") == "executed"
    ]
    latencies = [
        float(row["latency_ms"])
        for row in executed_results
        if row.get("latency_ms") is not None
    ]
    pairs: dict[str, list[dict[str, Any]]] = {}
    for row in executed_results:
        pairs.setdefault(str(row["case_id"]), []).append(row)
    stable_cases = 0
    for rows in pairs.values():
        if len(rows) != 2:
            continue
        signature = lambda row: (
            row["answerability"],
            tuple(row["evidence_ids"]),
            tuple(row["citation_ids"]),
        )
        if signature(rows[0]) == signature(rows[1]):
            stable_cases += 1

    summary = {
        "suite": ANSWERABILITY_QUALIFICATION_SUITE,
        "requested_model": str(resolved.model_name or ""),
        "model_id": str(resolved.model_id or ""),
        "provider_id": str(resolved.provider_id or ""),
        "config_version": int(resolved.config_version or 0),
        "profile": profile.model_dump(),
        "service_run_count": len(executed_results),
        "logical_invocation_count": len(executed_results),
        "http_attempt_count": total_http_calls,
        # Kept as a compatibility alias for existing offline readers.
        "http_model_call_count": total_http_calls,
        "retry_count": sum(
            int(row.get("interface_retries") or 0) for row in executed_results
        ),
        "unexecuted_case_count": len(
            {
                str(row.get("case_id") or "")
                for row in run_results
                if row.get("status") == "not_executed"
            }
        ),
        "unexecuted_run_count": sum(
            row.get("status") == "not_executed" for row in run_results
        ),
        "unexecuted_runs": [
            {
                "case_id": row.get("case_id"),
                "repeat": row.get("repeat"),
                "reason": row.get("not_executed_reason"),
            }
            for row in run_results
            if row.get("status") == "not_executed"
        ],
        "schema_success_count": sum(
            row["schema_success"] is True for row in executed_results
        ),
        "host_validation_success_count": sum(
            row["host_validation_success"] is True for row in executed_results
        ),
        "generation_error_count": sum(
            bool(row["generation_error"]) for row in executed_results
        ),
        "incorrect_direct_count": sum(
            bool(row["incorrect_direct"]) for row in executed_results
        ),
        "provenance_complete_count": sum(
            bool(row["provenance_complete"]) for row in executed_results
        ),
        "stable_case_count": stable_cases,
        "latency_ms": {
            "min": min(latencies) if latencies else None,
            "median": sorted(latencies)[len(latencies) // 2] if latencies else None,
            "p95": _p95(latencies),
            "max": max(latencies) if latencies else None,
        },
    }
    passed = bool(
        len(run_results) == 12
        and len(executed_results) == 12
        and total_http_calls == 12
        and summary["retry_count"] == 0
        and summary["unexecuted_case_count"] == 0
        and summary["schema_success_count"] == 12
        and summary["host_validation_success_count"] == 12
        and summary["generation_error_count"] == 0
        and summary["incorrect_direct_count"] == 0
        and summary["provenance_complete_count"] == 12
        and stable_cases == 6
        and float(summary["latency_ms"]["p95"] or 999999) <= 12000
        and float(summary["latency_ms"]["max"] or 999999) <= 30000
    )
    summary["qualified"] = passed
    summary["qualification_health_id"] = None
    if args.write_qualification:
        summary["qualification_health_id"] = _persist_qualification(
            resolved=resolved,
            profile=profile,
            passed=passed,
            run_results=run_results,
            summary={**summary, "qualification_health_id": None},
        )
    _write(args.output_dir / "qualification-runs.json", run_results)
    _write(args.output_dir / "qualification-summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
