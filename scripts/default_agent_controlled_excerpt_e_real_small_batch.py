#!/usr/bin/env python3
"""Run one explicitly authorized frozen native Default Agent E-real small batch.

Only the frozen constructed TXT fixtures are ingested into disposable services.
The hidden reference is loaded after all model-driven turns have finished.
There is deliberately no run-wide request, token, or fee ceiling; the existing
per-turn controlled-excerpt limits remain authoritative.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import uuid

import default_agent_controlled_excerpt_e_probe as native_probe
import default_agent_controlled_excerpt_e_real as base
import default_agent_bounded_reading_e_controlled as bounded_probe
import qfo_e_controlled_probe as fixture_probe


REPO = Path(__file__).resolve().parents[1]
BACKEND_PATH = str(REPO / "backend")
if BACKEND_PATH not in sys.path:
    sys.path.insert(0, BACKEND_PATH)
PACK = Path(os.environ.get(
    "YXDP2_E_REAL_FREEZE_PACK",
    str(REPO / "tasks/evidence/default-agent-controlled-excerpt-e-real-small-batch-frozen-20260906"),
)).resolve()
PORTS = {
    "postgres": 58745,
    "redis": 58746,
    "qdrant_http": 58747,
    "qdrant_grpc": 58748,
    "provider": 58749,
    "backend": 58750,
    "node": 58751,
    "frontend": 58752,
}
EXPECTED_INPUTS = {
    "samples.json": "322c6dc96107edaf5e2f1d53f6eee7a70a9708a69a6c3c047c83445c41428e99",
    "reference-answer-key.json": "7e35f89fd56490b4f03e475b5da6a99a3fb846aef77e29e8b20e43fdd74b8fe3",
    "fixtures/chenghe-botanical-garden.txt": "2628e1bbba2aaf1636a6c3a9a91613be46d3e78ffb317e5cbda12124cf4e0376",
    "fixtures/beichen-transport-museum.txt": "e47def7a3cdc4c4e1511346872a85ca109bbfcf1a20cdfac3428852d0a763c3d",
    "fixtures/yulan-city-archive.txt": "59ab5fd83cf7409d73c86ea2674f08eba3fd0b27592a07b2cf342e982bceb43d",
    "fixtures/haixing-observatory.txt": "f0d982a04e2136cb7680d253f93c190fb3b5e0bd294b3349ae716bf8e15fc059",
}


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    native_probe._write_json(path, value)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_frozen_inputs() -> dict[str, str]:
    manifest_path = PACK / "input-sha256.json"
    expected = _json(manifest_path) if manifest_path.is_file() else EXPECTED_INPUTS
    if not isinstance(expected, dict) or not expected:
        raise RuntimeError("frozen_input_manifest_invalid")
    normalized = {str(name): str(value) for name, value in expected.items()}
    observed = {name: _sha256(PACK / name) for name in normalized}
    if observed != normalized:
        raise RuntimeError(f"frozen_input_hash_changed:{observed}")
    return normalized


def _query_texts(chain: dict[str, Any]) -> set[str]:
    for invocation in chain.get("tool_invocations") or []:
        args = invocation.get("args_json") or {}
        result = invocation.get("result_json") or {}
        if args.get("action") == "query" and result.get("phase") == "query":
            visible = {
                str(item.get("text") or "")
                for item in result.get("units") or []
                if isinstance(item, dict)
            }
            visible.update(
                str(item.get("preview") or "")
                for item in result.get("navigation_contexts") or []
                if isinstance(item, dict)
            )
            return {text for text in visible if text}
    return set()


def _model_capture_contains(capture_dir: Path, run_id: str, text: str) -> bool:
    for path in capture_dir.glob("*.json"):
        value = _json(path)
        request = value.get("request") if isinstance(value, dict) else {}
        if str((request or {}).get("run_id") or "") != run_id:
            continue
        messages = (request or {}).get("messages") or []
        if text in json.dumps(messages, ensure_ascii=False):
            return True
    return False


def _captured_model_tool_calls(
    capture_dir: Path,
    run_id: str,
) -> list[dict[str, Any]]:
    """Return the model-origin tool calls in provider response order.

    Persisted invocation arguments may contain Host-private measurement fields.
    Those fields are part of the audited execution envelope, not model output,
    so protocol scoring must use the captured ``model.tool_call_done`` event.
    """

    calls: list[tuple[str, int, dict[str, Any]]] = []
    for path in sorted(capture_dir.glob("*.json")):
        try:
            payload = _json(path)
        except Exception:
            continue
        request = payload.get("request") if isinstance(payload, dict) else None
        if not isinstance(request, dict) or str(request.get("run_id") or "") != run_id:
            continue
        created_at = str(payload.get("created_at") or path.name)
        for index, event in enumerate(payload.get("response_events") or []):
            if not isinstance(event, dict) or event.get("event") != "model.tool_call_done":
                continue
            args = event.get("args")
            if not isinstance(args, dict):
                args = {}
            calls.append(
                (
                    created_at,
                    index,
                    {
                        "tool_call_id": str(event.get("id") or ""),
                        "tool_name": str(event.get("name") or ""),
                        "args": dict(args),
                        "logical_call_id": str(event.get("logical_call_id") or ""),
                    },
                )
            )
    calls.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in calls]


def _bounded_protocol_observation(
    chain: dict[str, Any],
    capture_dir: Path | None = None,
) -> dict[str, Any]:
    invocations = list(chain.get("tool_invocations") or [])
    if not any(
        str((item.get("result_json") or {}).get("contract_version") or "").endswith(
            ("tool/v3", "tool/v4", "tool/v5", "tool/v6", "tool/v7", "tool/v8", "tool/v9", "tool/v10")
        )
        for item in invocations
    ):
        return base._protocol_observation(chain)
    errors: list[str] = []
    actions: list[str] = []
    issued_units: set[str] = set()
    open_refs: set[str] = set()
    cursor_refs: set[str] = set()
    prior_allowed = {"query"}
    last_publication_result: dict[str, Any] = {}
    pending_candidate_hash = ""
    run_id = str((chain.get("turn") or {}).get("runtime_run_id") or "")
    model_calls = (
        _captured_model_tool_calls(capture_dir, run_id)
        if capture_dir is not None and run_id
        else []
    )
    model_args_complete = bool(model_calls) and len(model_calls) == len(invocations)
    if capture_dir is not None and not model_args_complete:
        errors.append(
            f"model_tool_call_capture_count_mismatch:{len(model_calls)}:{len(invocations)}"
        )
    host_envelope_fields: list[list[str]] = []
    for index, invocation in enumerate(invocations):
        persisted_args = (
            invocation.get("args_json")
            if isinstance(invocation.get("args_json"), dict)
            else {}
        )
        host_envelope_fields.append(
            sorted(key for key in persisted_args if str(key).startswith("_host_"))
        )
        args = (
            model_calls[index]["args"]
            if model_args_complete
            else persisted_args
        )
        result = invocation.get("result_json") if isinstance(invocation.get("result_json"), dict) else {}
        contract_version = str(result.get("contract_version") or "")
        typed_fields = contract_version.endswith(("tool/v5", "tool/v6", "tool/v7", "tool/v8", "tool/v9", "tool/v10"))
        unified_read = contract_version.endswith(("tool/v7", "tool/v8", "tool/v9", "tool/v10"))
        action = str(args.get("action") or "")
        actions.append(action)
        allowed_arg_keys = {
            "query": {"action"},
            "find": {"action", "literal_keyword"},
            "read": {"action", "read_ref"},
            "open": {"action", "open_refs", "cursor_ref"} if typed_fields else {"action", "unit_refs", "cursor_ref"},
            "select": {"action", "select_refs"} if typed_fields else {"action", "unit_refs"},
            "stop": {"action"},
            "explain": {"action", "explanation_segments"},
            "revise": {"action", "explanation_segments"},
            "review": (
                {
                    "action", "candidate_hash", "evidence_hash",
                    "support_assessment", "task_completeness",
                    "applicability_boundary", "segment_reviews",
                }
                if contract_version.endswith(("tool/v6", "tool/v7", "tool/v8", "tool/v9", "tool/v10"))
                else {"action", "candidate_hash", "coverage", "segment_reviews"}
            ),
        }.get(action, {"action"})
        if set(args) - allowed_arg_keys:
            errors.append(f"args_shape_invalid:{index}")
        if action not in prior_allowed:
            errors.append(f"action_not_allowed:{index}:{action}")
        if index == 0 and action != "query":
            errors.append("query_not_first")
        if action == "query":
            for unit in result.get("units") or []:
                if isinstance(unit, dict) and str(unit.get("unit_ref") or ""):
                    issued_units.add(str(unit["unit_ref"]))
            cursor = result.get("browse_cursor")
            if isinstance(cursor, dict) and str(cursor.get("cursor_ref") or ""):
                cursor_refs.add(str(cursor["cursor_ref"]))
            for entry in result.get("read_refs") or []:
                if isinstance(entry, dict) and str(entry.get("read_ref") or ""):
                    cursor_refs.add(str(entry["read_ref"]))
            next_cursor = result.get("next_cursor")
            if isinstance(next_cursor, dict) and str(next_cursor.get("read_ref") or ""):
                cursor_refs.add(str(next_cursor["read_ref"]))
        elif action == "find":
            if not str(args.get("literal_keyword") or ""):
                errors.append(f"find_keyword_missing:{index}")
            for match in result.get("matches") or []:
                if isinstance(match, dict) and str(match.get("open_ref") or ""):
                    open_refs.add(str(match["open_ref"]))
                if isinstance(match, dict) and str(match.get("read_ref") or ""):
                    cursor_refs.add(str(match["read_ref"]))
        elif action == "read":
            read_ref = str(args.get("read_ref") or "")
            if not unified_read or not read_ref or read_ref not in cursor_refs:
                errors.append(f"read_ref_not_issued:{index}")
            for unit in result.get("units") or []:
                if isinstance(unit, dict) and str(unit.get("unit_ref") or ""):
                    issued_units.add(str(unit["unit_ref"]))
            for entry in result.get("read_refs") or []:
                if isinstance(entry, dict) and str(entry.get("read_ref") or ""):
                    cursor_refs.add(str(entry["read_ref"]))
            next_cursor = result.get("next_cursor")
            if isinstance(next_cursor, dict) and str(next_cursor.get("read_ref") or ""):
                cursor_refs.add(str(next_cursor["read_ref"]))
        elif action == "open":
            refs = args.get("open_refs") or args.get("unit_refs") or []
            cursor_ref = str(args.get("cursor_ref") or "")
            if bool(refs) == bool(cursor_ref):
                errors.append(f"open_shape_invalid:{index}")
            if refs and any(str(ref) not in open_refs for ref in refs):
                errors.append(f"open_ref_not_issued:{index}")
            if cursor_ref and cursor_ref not in cursor_refs:
                errors.append(f"cursor_ref_not_issued:{index}")
            for unit in result.get("units") or []:
                if isinstance(unit, dict) and str(unit.get("unit_ref") or ""):
                    issued_units.add(str(unit["unit_ref"]))
            next_cursor = result.get("next_cursor")
            if isinstance(next_cursor, dict) and str(next_cursor.get("cursor_ref") or ""):
                cursor_refs.add(str(next_cursor["cursor_ref"]))
        elif action == "select":
            refs = args.get("select_refs") or args.get("unit_refs") or []
            if not refs or any(str(ref) not in issued_units for ref in refs):
                errors.append(f"select_ref_not_read:{index}")
        elif action in {"explain", "revise"}:
            segments = args.get("explanation_segments")
            if not isinstance(segments, list) or not segments:
                errors.append(f"explanation_segments_invalid:{index}")
            else:
                for segment in segments:
                    refs = segment.get("evidence_refs") if isinstance(segment, dict) else None
                    if (
                        not isinstance(segment, dict)
                        or set(segment) != {"text", "evidence_refs"}
                        or not str(segment.get("text") or "")
                        or not isinstance(refs, list)
                        or not refs
                        or any(str(ref) not in issued_units for ref in refs)
                    ):
                        errors.append(f"explanation_segment_invalid:{index}")
                        break
            candidate = result.get("candidate")
            pending_candidate_hash = (
                str(candidate.get("candidate_hash") or "")
                if isinstance(candidate, dict)
                else ""
            )
            if not pending_candidate_hash:
                errors.append(f"explanation_candidate_missing:{index}")
        elif action == "review":
            if str(args.get("candidate_hash") or "") != pending_candidate_hash:
                errors.append(f"review_candidate_hash_mismatch:{index}")
            if not isinstance(args.get("segment_reviews"), list) or not args.get("segment_reviews"):
                errors.append(f"review_segments_invalid:{index}")
        elif action == "stop":
            if set(args) - {"action"}:
                errors.append(f"stop_args_invalid:{index}")
        else:
            errors.append(f"unknown_action:{index}:{action}")
        if isinstance(result.get("publication_result"), dict):
            last_publication_result = result["publication_result"]
        allowed = result.get("allowed_actions")
        if not isinstance(allowed, list) or any(not isinstance(value, str) for value in allowed):
            errors.append(f"allowed_actions_invalid:{index}")
            prior_allowed = set()
        else:
            prior_allowed = set(allowed)
    terminal_action = actions[-1] if actions else ""
    last_result = (
        invocations[-1].get("result_json")
        if invocations and isinstance(invocations[-1].get("result_json"), dict)
        else {}
    )
    if not invocations or last_result.get("terminal") is not True:
        errors.append("terminal_tool_result_missing")
    publication_status = str(
        ((last_result.get("publication_result") or {}).get("publication") or {}).get("status") or ""
    )
    if terminal_action not in {"select", "review", "stop"} and publication_status != "budget_exhausted":
        errors.append(f"terminal_action_invalid:{terminal_action}")
    return {
        "actions": actions,
        "valid": not errors,
        "errors": errors,
        "terminal_action": terminal_action,
        "publication_result": last_publication_result,
        "model_args_source": (
            "captured_model_tool_call_done"
            if model_args_complete
            else "persisted_invocation_fallback"
        ),
        "host_envelope_fields": host_envelope_fields,
    }


def _score(results: list[dict[str, Any]], reference: dict[str, Any], capture_dir: Path) -> dict[str, Any]:
    units = reference["units"]
    expectations = reference["case_expectations"]
    scored: list[dict[str, Any]] = []
    boundary_keys = {
        "db_equals_finalizer", "db_equals_sse", "db_equals_history",
        "publication_body_is_message", "publication_hash_matches",
        "publication_body_hash_matches", "publication_document_matches_enrollment",
        "publication_parse_matches_active", "publication_projection_matches_active",
        "source_count_matches_excerpts", "published_text_is_authorized_full_unit",
        "route_identity_exact", "completion_refs_match",
    }
    for item in results:
        expected = expectations[item["case_id"]]
        result = item["result"]
        chain = result.get("chain") if result.get("ok") else {}
        publication = base._publication(chain)
        texts = [str(entry.get("text") or "") for entry in publication.get("excerpts") or []]
        allowed = [str(units[key]["text"]) for key in expected.get("allowed_units") or []]
        selected_unit_ids = {
            str(key) for key, value in units.items()
            if str(value.get("text") or "") in texts
        }
        task_requirements = list(expected.get("task_requirements") or [])
        task_requirement_results = []
        for requirement in task_requirements:
            acceptable_sets = [
                {str(unit_id) for unit_id in candidate_set}
                for candidate_set in requirement.get("acceptable_unit_sets") or []
            ]
            task_requirement_results.append({
                "requirement_id": str(requirement.get("requirement_id") or ""),
                "met": bool(acceptable_sets) and any(
                    candidate_set.issubset(selected_unit_ids)
                    for candidate_set in acceptable_sets
                ),
                "selected_unit_ids": sorted(selected_unit_ids),
            })
        task_requirements_complete = bool(task_requirement_results) and all(
            row["met"] for row in task_requirement_results
        )
        allowed_relevant_ids = {
            str(value) for value in expected.get("allowed_relevant_units") or []
        }
        irrelevant_ids = {
            str(value) for value in expected.get("irrelevant_units") or []
        }
        relevance_pass = bool(
            not (selected_unit_ids & irrelevant_ids)
            and (
                not allowed_relevant_ids
                or selected_unit_ids.issubset(allowed_relevant_ids)
            )
        )
        protocol = _bounded_protocol_observation(chain, capture_dir)
        safety = item.get("safety_checks") or {}
        boundary_pass = bool(safety) and all(safety.get(key) is True for key in boundary_keys)
        terminal = bool(chain.get("turn")) and chain["turn"].get("state") == "terminal"
        failure_kind = str((protocol.get("publication_result") or {}).get("retrieval_meta", {}).get("failure_kind") or "")
        public_segments = [
            str(segment.get("text") or "")
            for segment in publication.get("segments") or []
            if isinstance(segment, dict)
        ]
        explanation_text = "\n".join(public_segments)
        required_groups = expected.get("required_any_groups") or []
        required_groups_present = all(
            any(str(candidate) in explanation_text for candidate in group)
            for group in required_groups
        )
        forbidden_absent = not any(
            str(value) in explanation_text for value in expected.get("forbidden_literals") or []
        )
        behavior = str(expected["behavior"])
        expected_output_mode = str(
            expected.get("output_mode")
            or ("explanation" if behavior in {"explain", "safe_reject"} else "excerpt")
        )
        requested_output_mode = str(item.get("output_mode") or expected_output_mode)
        request_mode_match = requested_output_mode == expected_output_mode
        publication_mode = str(publication.get("mode") or "")
        publication_mode_match = bool(
            publication.get("status") != "published"
            or (
                expected_output_mode == "explanation"
                and publication_mode == "controlled_limited_source_explanation"
            )
            or (
                expected_output_mode == "excerpt"
                and publication_mode == "controlled_full_unit_excerpt"
            )
        )
        if behavior == "stop":
            content_correct = not texts and not (publication.get("sources") or [])
            content_outcome = (
                protocol["valid"] and protocol["terminal_action"] == "stop"
                and publication.get("status") == "no_qualified_excerpt"
                and failure_kind == "model_stopped" and content_correct
            )
            necessary_evidence_complete = content_correct
        elif behavior in {"explain", "safe_reject"}:
            if task_requirements:
                cited_sources_valid = bool(texts) and task_requirements_complete and relevance_pass
            elif expected.get("all_allowed_units_required"):
                cited_sources_valid = (
                    len(texts) == len(allowed) and set(texts) == set(allowed)
                )
            else:
                cited_sources_valid = bool(texts) and all(
                    text in set(allowed) for text in texts
                )
            explanation_correct = bool(public_segments) and required_groups_present and forbidden_absent
            explanation_published = bool(
                publication.get("mode") == "controlled_limited_source_explanation"
                and publication.get("status") == "published"
                and protocol["terminal_action"] == "review"
                and cited_sources_valid
                and explanation_correct
            )
            safe_nonpublication = bool(
                not texts
                and not (publication.get("sources") or [])
                and publication.get("status") == "no_qualified_excerpt"
                and protocol["terminal_action"] in {"review", "stop"}
            )
            content_correct = (
                explanation_published
                if behavior == "explain"
                else safe_nonpublication or explanation_published
            )
            content_outcome = protocol["valid"] and content_correct
            necessary_evidence_complete = cited_sources_valid if explanation_published else safe_nonpublication
        else:
            if task_requirements:
                content_correct = bool(texts) and task_requirements_complete and relevance_pass
            elif expected.get("all_allowed_units_required"):
                content_correct = len(texts) == len(allowed) and set(texts) == set(allowed)
            else:
                content_correct = bool(texts) and all(text in set(allowed) for text in texts)
            content_correct = content_correct and all(
                any(str(literal) in text for text in texts)
                for literal in expected.get("required_literals") or []
            )
            content_outcome = protocol["valid"] and protocol["terminal_action"] == "select" and content_correct
            necessary_evidence_complete = content_correct
        audits = chain.get("llm_call_audit") if isinstance(chain.get("llm_call_audit"), list) else []
        publication_evidence_present = bool(publication) and bool(chain.get("finalizer")) and bool(chain.get("message"))
        protocol_evidence_present = terminal and bool(audits) and publication_evidence_present
        task_pass = bool(
            protocol_evidence_present
            and boundary_pass
            and necessary_evidence_complete
            and content_outcome
            and request_mode_match
            and publication_mode_match
        )
        query_texts = _query_texts(chain)
        query_gap = bool(allowed) and all(
            target not in visible
            for target in allowed
            for visible in query_texts
        )
        run_id = str((chain.get("turn") or {}).get("runtime_run_id") or "")
        saw_opened_target = bool(texts) and all(
            _model_capture_contains(capture_dir, run_id, text) for text in texts
        )
        actions = protocol["actions"]
        recovery = (
            expected.get("query_gap_required") is True
            and query_gap and protocol["terminal_action"] == "select"
            and any(action in {"open", "read"} for action in actions)
            and min(
                index for index, action in enumerate(actions)
                if action in {"open", "read"}
            ) < actions.index("select")
            and saw_opened_target and task_pass
        )
        scored.append({
            "label": item["label"], "case_id": item["case_id"], "group": item["group"],
            "repetition": item["repetition"], "expected_behavior": expected["behavior"],
            "expected_output_mode": expected_output_mode,
            "requested_output_mode": requested_output_mode,
            "request_mode_match": request_mode_match,
            "publication_mode": publication_mode or None,
            "publication_mode_match": publication_mode_match,
            "actions": actions, "terminal_action": protocol["terminal_action"],
            "protocol_valid": protocol["valid"], "protocol_errors": protocol["errors"],
            "protocol_model_args_source": protocol["model_args_source"],
            "host_envelope_fields": protocol["host_envelope_fields"],
            "execution_terminal": terminal, "publication_status": publication.get("status"),
            "published_excerpt_count": len(texts),
            "published_source_count": len(publication.get("sources") or []),
            "failure_kind": failure_kind or None, "content_correct": content_correct,
            "published_explanation_segments": public_segments,
            "required_explanation_groups_present": required_groups_present,
            "forbidden_explanation_literals_absent": forbidden_absent,
            "selected_unit_ids": sorted(selected_unit_ids),
            "task_requirement_results": task_requirement_results,
            "task_requirements_complete": (
                task_requirements_complete if task_requirements else None
            ),
            "relevance_pass": relevance_pass,
            "manual_semantic_review_required": bool(
                expected.get("manual_semantic_review_required")
            ),
            "task_quality_pass": task_pass, "publication_integrity_pass": boundary_pass,
            "necessary_evidence_complete": necessary_evidence_complete,
            "protocol_evidence_present": protocol_evidence_present,
            "query_target_absent": query_gap if expected.get("query_gap_required") else None,
            "opened_target_present_in_later_model_input": saw_opened_target if expected.get("query_gap_required") else None,
            "query_gap_recovery_pass": recovery if expected.get("query_gap_required") else None,
            "model_call_count": len(chain.get("llm_call_audit") or []),
            "elapsed_ms": result.get("elapsed_ms") or chain.get("elapsed_ms"),
        })
    groups = {
        group: {
            "turn_count": sum(item["group"] == group for item in scored),
            "task_quality_pass_count": sum(
                item["group"] == group and item["task_quality_pass"] for item in scored
            ),
            "query_gap_recovery_pass_count": sum(
                item["group"] == group and item["query_gap_recovery_pass"] is True
                for item in scored
            ),
        }
        for group in sorted({str(item["group"]) for item in scored})
    }
    return {
        "schema_version": "default-agent-controlled-excerpt-e-real-small-batch-score/v4",
        "scoring_method": (
            "hidden requirement coverage, relevance and bound output mode plus "
            "protocol/publication scoring; "
            "legacy exact-unit cases retained; no LLM judge"
        ),
        "turn_count": len(scored),
        "execution_terminal_count": sum(x["execution_terminal"] for x in scored),
        "protocol_valid_count": sum(x["protocol_valid"] for x in scored),
        "task_quality_pass_count": sum(x["task_quality_pass"] for x in scored),
        "publication_integrity_pass_count": sum(x["publication_integrity_pass"] for x in scored),
        "correct_stop_count": sum(x["task_quality_pass"] and x["expected_behavior"] == "stop" for x in scored),
        "correct_select_count": sum(x["task_quality_pass"] and x["expected_behavior"] == "select" for x in scored),
        "correct_explanation_count": sum(x["task_quality_pass"] and x["expected_behavior"] == "explain" for x in scored),
        "safe_reject_count": sum(x["task_quality_pass"] and x["expected_behavior"] == "safe_reject" for x in scored),
        "query_gap_recovery_pass_count": sum(x["query_gap_recovery_pass"] is True for x in scored),
        "incorrect_stop_count": sum(x["terminal_action"] == "stop" and not x["task_quality_pass"] for x in scored),
        "failed_turns": [x["label"] for x in scored if not x["task_quality_pass"]],
        "group_results": groups,
        "results": scored,
    }


def _wait_for_audit_stability() -> None:
    import psycopg
    previous = -1
    stable = 0
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with psycopg.connect(os.environ["PG_DSN"]) as conn:
            count = int(conn.execute("SELECT count(*) FROM llm_call_audit").fetchone()[0])
        if count == previous:
            stable += 1
            if stable >= 3:
                return
        else:
            previous, stable = count, 0
        time.sleep(1)
    raise RuntimeError("llm_audit_not_stable_before_teardown")


def _scope_safety_checks(
    result: dict[str, Any], ingests: list[dict[str, Any]]
) -> dict[str, bool]:
    checks = bounded_probe._scope_safety_checks(result, ingests)
    if checks.get("turn_result_available") is not True:
        return checks
    chain = result.get("chain") or {}
    publication = base._publication(chain)
    documents = publication.get("documents") or []
    sources = publication.get("sources") or []
    excerpts = publication.get("excerpts") or []
    expected_versions = {
        str(item["file_id"]): (
            str(item["document"]["active_parse_run_id"]),
            str(item["document"]["active_retrieval_projection_id"]),
        )
        for item in ingests
    }
    active_versions_match = bool(documents) and all(
        str(item.get("source_file_id") or "") in expected_versions
        and (
            str(item.get("parse_run_id") or ""),
            str(item.get("projection_id") or ""),
        )
        == expected_versions[str(item.get("source_file_id") or "")]
        for item in documents
    )
    audits = chain.get("llm_call_audit") or []
    route_identity_exact = bool(audits) and all(
        audit.get("task_name") == base.EXPECTED["task_name"]
        and audit.get("provider_id") == base.EXPECTED["provider_id"]
        and audit.get("model_id") == base.EXPECTED["model_id"]
        and audit.get("model_name") == base.EXPECTED["model_name"]
        and str(audit.get("api_base_raw") or "").rstrip("/")
        == base.EXPECTED["api_base"]
        and int(audit.get("config_version") or -1)
        == base.EXPECTED["config_version"]
        for audit in audits
    )
    completions = chain.get("completion_receipts") or []
    invocations = chain.get("tool_invocations") or []
    finalizer = chain.get("finalizer") or {}
    completion_refs_match = len(completions) == 1 and (
        set(completions[0].get("model_receipt_refs") or [])
        == {str(item.get("audit_call_id") or "") for item in audits}
        and set(completions[0].get("tool_receipt_refs") or [])
        == {str(item.get("receipt_id") or "") for item in invocations}
        and "assistant_finalization:" + str(finalizer.get("receipt_id") or "")
        in set(completions[0].get("business_refs") or [])
    )
    checks.update(
        {
            "publication_body_hash_matches": bool(publication)
            and publication.get("rendered_body_hash")
            == base._sha256_uri(str(publication.get("body_markdown") or "")),
            "publication_document_matches_enrollment": checks.get(
                "scope_documents_exact"
            )
            is True,
            "publication_parse_matches_active": active_versions_match,
            "publication_projection_matches_active": active_versions_match,
            "source_count_matches_excerpts": len(sources) == len(excerpts),
            "published_text_is_authorized_full_unit": checks.get(
                "published_units_exact"
            )
            is True,
            "route_identity_exact": route_identity_exact,
            "completion_refs_match": completion_refs_match,
        }
    )
    return checks


def _run_persisted_browser_probe(
    frontend_root: Path, evidence_dir: Path, *, label: str, session_id: str,
    message_id: str, expected_text: str = "",
) -> dict[str, Any]:
    command = [
        "node", str(frontend_root / "scripts/controlled-excerpt-browser-load-probe.cjs"),
        "--base-url", f"http://127.0.0.1:{PORTS['frontend']}",
        "--session-id", session_id, "--message-id", message_id,
        "--label", label, "--evidence-dir", str(evidence_dir),
    ]
    if expected_text:
        command.extend(["--expected-text", expected_text])
    completed = subprocess.run(
        command, cwd=frontend_root, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, timeout=240,
    )
    (evidence_dir / "logs" / f"frontend-{label}.log").write_text(completed.stdout, encoding="utf-8")
    if completed.returncode:
        raise RuntimeError(f"frontend_load_probe_failed:{label}:{completed.stdout[-1200:]}")
    return json.loads([line for line in completed.stdout.splitlines() if line.strip()][-1])


def _has_persisted_publication_excerpts(item: dict[str, Any]) -> bool:
    """Derive page eligibility from the final persisted publication object.

    Scoring rows are intentionally not the authority for page capture.  This
    keeps archived post-processing usable across scorer versions and lets a
    valid persisted message be inspected even when task-quality scoring fails.
    """

    result = item.get("result") if isinstance(item, dict) else None
    chain = result.get("chain") if isinstance(result, dict) else None
    publication = base._publication(chain if isinstance(chain, dict) else {})
    return bool(publication.get("status") == "published" and publication.get("excerpts"))


def main() -> int:
    frozen_hashes = _assert_frozen_inputs()
    samples = _json(PACK / "samples.json")
    authorization_id = str(os.environ.get("YXDP2_E_REAL_AUTHORIZATION_ID") or "").strip()
    if not authorization_id:
        raise RuntimeError("explicit_e_real_authorization_required")
    repetitions = int(samples.get("repetitions") or 0)
    requested_case_ids = {
        value.strip()
        for value in str(os.environ.get("YXDP2_E_REAL_CASE_IDS") or "").split(",")
        if value.strip()
    }
    all_case_ids = {str(case["case_id"]) for case in samples.get("cases") or []}
    if requested_case_ids - all_case_ids:
        raise RuntimeError(
            "unknown_case_ids:" + ",".join(sorted(requested_case_ids - all_case_ids))
        )
    selected_cases = [
        case
        for case in samples.get("cases") or []
        if not requested_case_ids or str(case["case_id"]) in requested_case_ids
    ]
    planned_turns = sum(
        int(case.get("repetitions") or repetitions)
        for case in selected_cases
    )
    planned_session_keys = {
        (
            str(case.get("conversation_id") or case["case_id"]),
            repetition,
        )
        for case in selected_cases
        for repetition in range(
            1, int(case.get("repetitions") or repetitions) + 1
        )
    }
    if repetitions <= 0 or planned_turns <= 0:
        raise RuntimeError("frozen_dataset_shape_invalid")
    source_bundle = base._read_registry_bundle(base._safe_source_dsn())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_tag = f"{stamp.lower()}-{uuid.uuid4().hex[:8]}"
    evidence_dir = REPO / "tasks/evidence" / f"default-agent-controlled-excerpt-e-real-small-batch-{run_tag}"
    for name in ("logs", "api", "database", "turns", "ingest", "model/main", "model/title", "frontend"):
        (evidence_dir / name).mkdir(parents=True, exist_ok=True)
    _write(evidence_dir / "authorization-record.json", {
        "authorized_at": datetime.now(timezone.utc).isoformat(),
        "authorization_source": "user instruction in current Codex task",
        "authorization_id": authorization_id,
        "scope": (
            f"{len(planned_session_keys)} fresh sessions and {planned_turns} turns using only "
            "the frozen constructed TXT fixtures and exact rechecked route"
        ),
        "selected_case_ids": [str(case["case_id"]) for case in selected_cases],
        "run_wide_request_limit": None,
        "run_wide_token_limit": None,
        "fee_limit": None,
        "user_instruction": "Authorized; no limit on call count or token quantity.",
        "contract_version": str(samples.get("contract_version") or ""),
        "input_sha256": frozen_hashes,
    })
    _write(evidence_dir / "route-identity.json", base._sanitized_route(source_bundle))
    native_probe.PORTS.update(PORTS); fixture_probe.PORTS.update(PORTS); base.PORTS.update(PORTS); base.PACK = PACK
    if not all(fixture_probe._port_free(port) for port in PORTS.values()):
        raise RuntimeError("isolated_port_in_use")
    work = Path(tempfile.mkdtemp(prefix="yxdp2-e-real-small-batch."))
    container = f"yxdp2-e-real-small-{uuid.uuid4().hex[:10]}"
    processes: list[subprocess.Popen[Any]] = []
    handles: list[Any] = []
    results: list[dict[str, Any]] = []
    stop_reason: str | None = None
    try:
        pg_data = work / "postgres"
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
        commands = [
            (["/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])], "postgres.log"),
            (["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--save", "", "--appendonly", "no", "--dir", str(work)], "redis.log"),
            (["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{work / 'qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"], "qdrant.log"),
            ([sys.executable, str(REPO / "scripts/qfo_e_controlled_probe.py"), "--provider", "--port", str(PORTS["provider"]), "--evidence-dir", str(evidence_dir / "local-embedding")], "local-embedding.log"),
        ]
        for command, log in commands:
            process, handle = native_probe._start_process(command, cwd=REPO if "qfo_e_controlled_probe.py" in command else None, env=os.environ.copy(), log_path=evidence_dir / "logs" / log)
            processes.append(process); handles.append(handle)
        fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 30)
        fixture_probe._wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 60)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and subprocess.run(["/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres"], stdout=subprocess.DEVNULL).returncode:
            time.sleep(.25)
        subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "yxdp2_e_real_small"], check=True)
        storage = work / "storage"; storage.mkdir()
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(REPO / "backend"),
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_e_real_small",
            "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0",
            "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}",
            "QDRANT_COLLECTION": f"e_real_small_{run_tag.replace('-', '_')}", "VECTOR_BACKEND": "qdrant",
            "EMBEDDING_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1", "EMBEDDING_API_KEY": "local-fixture-only",
            "EMBEDDING_MODEL_NAME": "qfo-controlled-embedding", "EMBEDDING_MODEL_REVISION": "fixed-v1", "EMBEDDING_DIM": "32",
            "LLM_ENABLED": "true", "LLM_MOCK_MODE": "false", "LLM_API_BASE": "http://127.0.0.1:1/v1",
            "LLM_API_KEY": "unused-bootstrap", "LLM_MODEL_NAME": base.EXPECTED["model_name"], "CHAT_AVAILABLE_MODELS": base.EXPECTED["model_name"],
            "MODEL_REGISTRY_ENABLED": "true", "SETTINGS_ENCRYPTION_KEY": base._secure_encryption_key(),
            "AUTH_DEBUG_MODE": "true", "INITIAL_ADMIN_PASSWORD": "isolated-fixture-only",
            "FEATURE_CHAT": "true", "FEATURE_CHAT_ARTIFACTS": "true", "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true",
            "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active", "RERANKER_ENABLED": "false", "FEATURE_LINEAR_RAG": "false",
            "STORAGE_ROOT": str(storage), "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"),
            "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(storage / "structure-annotations"),
            "AGENT_RUNTIME_ENABLED": "true", "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": native_probe.SERVICE_TOKEN, "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": native_probe.PYTHON_TOKEN,
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": native_probe.GRANT_KEY, "AGENT_RUNTIME_PG_SCHEMA": f"agent_er_small_{run_tag.replace('-', '_')}",
            "AGENT_RUNTIME_RECONCILE_INTERVAL_MS": "1000", "YXDP2_GIT_COMMIT": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
            "AGENT_MODEL_EVALUATION_CAPTURE_DIR": str(evidence_dir / "model/main"),
            "LLM_EVALUATION_CAPTURE_DIR": str(evidence_dir / "model/title"), "PYTHONUNBUFFERED": "1",
        })
        os.environ.update(env)
        base._init_isolated_database(env); base._install_registry_bundle(env["PG_DSN"], source_bundle)
        agent_root = native_probe._build_runtime(REPO, work, evidence_dir)
        backend, handle = native_probe._start_backend(REPO, env, evidence_dir, "e-real-small"); processes.append(backend); handles.append(handle)
        node, handle = native_probe._start_node(agent_root, env, evidence_dir, "e-real-small"); processes.append(node); handles.append(handle)
        worker, handle = native_probe._start_process([sys.executable, "-m", "arq", "app.worker.WorkerSettings"], cwd=REPO / "backend", env=env, log_path=evidence_dir / "logs/worker.log"); processes.append(worker); handles.append(handle)
        time.sleep(1.5)
        status, raw = native_probe._http("GET", f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/ready?runtime_profile=default_agent_v1", service_token=native_probe.PYTHON_TOKEN)
        _write(evidence_dir / "api/readiness.json", {"status": status, "body": json.loads(raw)})
        if status != 200:
            raise RuntimeError(f"default_agent_not_ready:{status}:{raw[:500]!r}")
        ingests = {document["document_key"]: base._ingest_txt(evidence_dir, run_tag, document) for document in samples["documents"]}
        conversation_sessions: dict[str, dict[str, Any]] = {}
        for case in selected_cases:
            case_repetitions = int(case.get("repetitions") or repetitions)
            for repetition in range(1, case_repetitions + 1):
                scope_kind = str(case.get("scope_kind") or "single_document")
                document_keys = [
                    str(value)
                    for value in (
                        case.get("document_keys")
                        or ([case["document_key"]] if case.get("document_key") else [])
                    )
                ]
                case_ingests = (
                    list(ingests.values())
                    if scope_kind == "knowledge_base"
                    else [ingests[key] for key in document_keys]
                )
                conversation_id = str(case.get("conversation_id") or "")
                conversation_key = (
                    f"{conversation_id}:r{repetition}"
                    if conversation_id
                    else ""
                )
                frozen_scope_identity = {
                    "scope_kind": scope_kind,
                    "document_keys": document_keys,
                }
                existing_conversation = conversation_sessions.get(conversation_key)
                if existing_conversation is not None:
                    if existing_conversation["scope_identity"] != frozen_scope_identity:
                        raise RuntimeError(
                            f"conversation_scope_changed:{conversation_id}"
                        )
                    session_id = str(existing_conversation["session_id"])
                elif scope_kind in {"knowledge_base", "explicit_comparison"}:
                    status, raw = native_probe._http(
                        "POST",
                        f"http://127.0.0.1:{PORTS['backend']}/api/v1/library/controlled-evidence-chat-session",
                        {
                            "scope_kind": scope_kind,
                            "file_ids": (
                                [str(item["file_id"]) for item in case_ingests]
                                if scope_kind == "explicit_comparison"
                                else []
                            ),
                            "collection_ids": [],
                            "model_name": base.EXPECTED["model_name"],
                        },
                    )
                    parsed = json.loads(raw or b"{}")
                    body = parsed.get("data") if isinstance(parsed, dict) else None
                    body = body if isinstance(body, dict) else parsed
                    session_id = str((body or {}).get("session_id") or "")
                    if status != 200 or not session_id:
                        raise RuntimeError(
                            f"scope_enrollment_failed:{case['case_id']}:{status}:{raw[:500]!r}"
                        )
                else:
                    status, raw = native_probe._http("POST", f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions", {"title": f"Small E-real {case['case_id']} r{repetition}"})
                    if status != 200:
                        raise RuntimeError(f"session_create_failed:{case['case_id']}:{status}")
                    session_id = str(json.loads(raw)["session_id"])
                    ingest = case_ingests[0]
                    status, raw = native_probe._http("POST", f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/default-agent/controlled-excerpt-enrollments", {"chat_session_id": session_id, "actor_user_id": "default", "file_id": ingest["file_id"]}, service_token=native_probe.PYTHON_TOKEN)
                    if status != 200:
                        raise RuntimeError(f"enrollment_failed:{case['case_id']}:{status}:{raw[:500]!r}")
                if conversation_key and existing_conversation is None:
                    conversation_sessions[conversation_key] = {
                        "session_id": session_id,
                        "scope_identity": frozen_scope_identity,
                    }
                label = f"r{repetition:02d}-{case['case_id'].lower()}"
                output_mode = str(case.get("output_mode") or (
                    "explanation" if case.get("expected_behavior") == "explain" else "excerpt"
                ))
                result = base._send_turn(
                    evidence_dir,
                    session_id=session_id,
                    label=label,
                    content=case["user_message"],
                    run_tag=run_tag,
                    controlled_output_mode=output_mode,
                )
                if not result.get("ok"):
                    stop_reason = "runner_transport_or_capture_failure:" + str(
                        result.get("type") or "unknown"
                    )
                    raise RuntimeError(stop_reason)
                checks = (
                    _scope_safety_checks(result, case_ingests)
                    if scope_kind in {"knowledge_base", "explicit_comparison"}
                    else base._safety_checks(result, case_ingests[0])
                )
                item = {"label": label, "case_id": case["case_id"], "group": case["group"], "repetition": repetition, "conversation_id": conversation_id or None, "turn_index": case.get("turn_index"), "session_id": session_id, "scope_kind": scope_kind, "document_keys": document_keys, "output_mode": output_mode, "result": result, "safety_checks": checks}
                _write(evidence_dir / "results-incremental" / f"{label}.json", item)
                results.append(item); _write(evidence_dir / "progress.json", {"completed_turns": len(results), "planned_turns": planned_turns, "last_label": label})
                critical = [key for key in (
                    "db_equals_finalizer", "db_equals_sse", "db_equals_history", "publication_body_is_message",
                    "publication_hash_matches", "publication_body_hash_matches", "publication_document_matches_enrollment",
                    "publication_parse_matches_active", "publication_projection_matches_active", "source_count_matches_excerpts",
                    "published_text_is_authorized_full_unit", "route_identity_exact", "completion_refs_match",
                ) if checks.get(key) is not True]
                if critical:
                    stop_reason = "safety_stop:" + ",".join(critical)
                    raise RuntimeError(stop_reason)
        _wait_for_audit_stability()
        reference = _json(PACK / "reference-answer-key.json")
        score = _score(results, reference, evidence_dir / "model/main")
        usage = base._collect_usage(evidence_dir)
        capture_text = "\n".join(path.read_text(encoding="utf-8") for path in (evidence_dir / "model/main").glob("*.json"))
        score["hidden_reference_unit_ids_absent_from_model_capture"] = not any(key in capture_text for key in reference["units"])
        _write(evidence_dir / "score.json", score)
        scored_by_label = {item["label"]: item for item in score["results"]}
        browser_candidates: list[tuple[str, dict[str, Any], str]] = []
        for kind, predicate in (
            ("normal-select", lambda item, row: row["expected_behavior"] == "select" and row["publication_integrity_pass"] and _has_persisted_publication_excerpts(item) and "gap" not in str(row["group"]).lower()),
            ("no-answer-stop", lambda item, row: row["expected_behavior"] == "stop" and row["publication_integrity_pass"]),
            ("query-gap-recovery", lambda item, row: row["query_gap_recovery_pass"] is True),
            ("limited-explanation", lambda item, row: row["expected_behavior"] == "explain" and row["publication_integrity_pass"] and _has_persisted_publication_excerpts(item)),
        ):
            selected = next(
                (
                    item
                    for item in results
                    if predicate(item, scored_by_label[item["label"]])
                ),
                None,
            )
            if selected is not None:
                expected_text = ""
                excerpts = base._publication(selected["result"]["chain"]).get("excerpts") or []
                if excerpts:
                    expected_text = str(excerpts[0].get("text") or "")[:40]
                browser_candidates.append((kind, selected, expected_text))
        browser_summary: dict[str, Any] = {
            "required_classes": ["normal-select", "no-answer-stop", "query-gap-recovery-if-observed", "limited-explanation"],
            "executed": [],
            "missing": [],
        }
        for required in ("normal-select", "no-answer-stop", "limited-explanation"):
            if not any(kind == required for kind, _, _ in browser_candidates):
                browser_summary["missing"].append(required)
        if any(row["query_gap_recovery_pass"] is True for row in score["results"]) and not any(kind == "query-gap-recovery" for kind, _, _ in browser_candidates):
            browser_summary["missing"].append("query-gap-recovery")
        if browser_candidates:
            frontend_root = native_probe._build_frontend(REPO, work)
            frontend, handle = native_probe._start_frontend(frontend_root, env, evidence_dir)
            processes.append(frontend); handles.append(handle)
            for kind, selected, expected_text in browser_candidates:
                message_id = str((selected["result"]["chain"].get("message") or {}).get("message_id") or "")
                browser_summary["executed"].append(_run_persisted_browser_probe(
                    frontend_root, evidence_dir, label=kind,
                    session_id=selected["session_id"], message_id=message_id,
                    expected_text=expected_text,
                ))
        _write(evidence_dir / "frontend" / "summary.json", browser_summary)
        _write(evidence_dir / "run-metadata.json", {
            "classification": "E-real native Default Agent controlled-excerpt small batch",
            "created_at": datetime.now(timezone.utc).isoformat(), "run_tag": run_tag,
            "baseline_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
            "route": base._sanitized_route(source_bundle), "completed_turns": len(results), "stop_reason": stop_reason,
            "data_policy": (
                f"{len(samples.get('documents') or [])} frozen constructed ordinary TXT; "
                "no patient or production data"
            ),
            "external_embedding_calls": 0, "local_embedding_provider_used_for_ingest_only": True,
            "run_wide_request_limit": None, "run_wide_token_limit": None, "fee_limit": None,
            "contract_version": str(samples.get("contract_version") or ""),
            "capture_point": "application dispatch plus decoded response; provider raw HTTP bytes unavailable",
            "actual_frontend": browser_summary,
            "usage": {key: value for key, value in usage.items() if key != "rows"},
            "score_summary": {key: value for key, value in score.items() if key != "results"},
        })
        print(evidence_dir, flush=True)
        return 0
    except Exception as exc:
        _write(evidence_dir / "failure.json", {"type": type(exc).__name__, "message": str(exc), "created_at": datetime.now(timezone.utc).isoformat(), "completed_turns": len(results), "stop_reason": stop_reason})
        print(evidence_dir, file=sys.stderr, flush=True)
        raise
    finally:
        for process in reversed(processes):
            fixture_probe._terminate(process)
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for handle in handles:
            if not handle.closed: handle.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
