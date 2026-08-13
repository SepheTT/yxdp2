#!/usr/bin/env python3
"""Deterministic, read-only evidence collector for Default Agent capability decisions."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.database import get_conn, loads_json
from app.services.artifact_file_validation import validate_run_artifact_file
from app.services.capability_library_service import list_capability_library
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID


SCHEMA_VERSION = "default-agent-capability-decision-evidence/v2"
EXPECTED_MODEL = "qwen3.6-27b"
SELECTION_TOOL = "request_skill_selection"


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--ppt-skill-id", required=True)
    parser.add_argument("--ppt-version-id", required=True)
    parser.add_argument("--ppt-parent-run-id", required=True)
    parser.add_argument("--architecture-skill-id", required=True)
    parser.add_argument("--architecture-version-id", required=True)
    parser.add_argument("--architecture-parent-run-id", required=True)
    parser.add_argument("--ambiguous-selection-run-id", required=True)
    parser.add_argument("--confirmation-selection-run-id", required=True)
    parser.add_argument("--entry-shell-skill-id", required=True)
    parser.add_argument("--entry-shell-selection-run-id", required=True)
    parser.add_argument("--unavailable-canary-skill-id", required=True)
    parser.add_argument("--unavailable-canary-run-id", required=True)
    parser.add_argument("--requested-target-run-id", required=True)
    parser.add_argument("--native-after-discovery-run-id", required=True)
    parser.add_argument("--output", required=True, help="JSON evidence output path; a sibling .md is also written")
    return parser.parse_args()


def _one(conn: Any, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def _all(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _events(conn: Any, run_id: str) -> list[dict[str, Any]]:
    rows = _all(
        conn,
        """
        SELECT seq, event_type, status, label, detail, payload_json
        FROM general_run_events
        WHERE run_id = %s
        ORDER BY seq
        """,
        (run_id,),
    )
    for row in rows:
        row["payload"] = loads_json(row.pop("payload_json", None), {})
    return rows


def _tool_name(event: dict[str, Any]) -> str:
    return str((event.get("payload") or {}).get("tool") or "")


def _matching_tool_events(
    events: list[dict[str, Any]],
    *,
    event_type: str,
    tool: str,
) -> list[dict[str, Any]]:
    return [
        event
        for event in events
        if event["event_type"] == event_type and _tool_name(event) == tool
    ]


def _only_event(events: list[dict[str, Any]], *, event_type: str, tool: str) -> dict[str, Any]:
    matches = _matching_tool_events(events, event_type=event_type, tool=tool)
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one {event_type}/{tool}; found {len(matches)}")
    return matches[0]


def _assert_later_llm_round(
    events: list[dict[str, Any]],
    *,
    after_seq: int,
    before_seq: int,
    run_id: str,
) -> None:
    if not any(
        event["event_type"] == "llm_round_started"
        and after_seq < int(event["seq"]) < before_seq
        for event in events
    ):
        raise AssertionError(
            f"missing later llm_round_started between seq {after_seq} and {before_seq} for {run_id}"
        )


def _assert_no_synthetic_tool_calls(events: list[dict[str, Any]], *, run_id: str) -> None:
    synthetic = [
        event
        for event in events
        if event["event_type"] in {"tool_call_started", "tool_call_finished", "tool_call_failed"}
        and (event.get("payload") or {}).get("synthetic_decision_source") not in {None, ""}
    ]
    if synthetic:
        raise AssertionError(f"synthetic tool-call evidence is forbidden for {run_id}")


def _event_evidence(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    for event in events:
        payload = event.get("payload") or {}
        if event["event_type"] == "llm_round_started":
            evidence.append(
                {
                    "seq": event["seq"],
                    "event_type": event["event_type"],
                    "round": payload.get("round"),
                }
            )
            continue
        if event["event_type"] not in {
            "tool_call_started",
            "tool_call_finished",
            "tool_call_failed",
            "capability_discovery_required",
            "capability_discovery_refinement",
            "capability_selection_required",
            "terminal_result_failed",
            "failed",
            "completed",
        }:
            continue
        item: dict[str, Any] = {
            "seq": event["seq"],
            "event_type": event["event_type"],
            "status": event["status"],
            "tool": _tool_name(event),
            "synthetic_decision_source": payload.get("synthetic_decision_source"),
        }
        args = payload.get("args")
        if isinstance(args, dict):
            if item["tool"] == "list_skills":
                item["args"] = {
                    "keyword": args.get("keyword"),
                    "limit": args.get("limit"),
                }
            elif item["tool"] == SELECTION_TOOL:
                item["args"] = {
                    "reason": args.get("reason"),
                    "skill_ids": args.get("skill_ids"),
                }
            elif item["tool"] == "run_skill":
                item["args"] = {"skill_id": args.get("skill_id")}
        if event["event_type"] in {
            "capability_discovery_required",
            "capability_discovery_refinement",
            "terminal_result_failed",
        }:
            item["code"] = payload.get("code")
            item["control_transfer"] = payload.get("control_transfer")
        selection = payload.get("selection")
        if isinstance(selection, dict):
            item["selection"] = {
                "reason": selection.get("reason"),
                "candidates": [
                    {
                        "skill_id": candidate.get("skill_id"),
                        "skill_name": candidate.get("skill_name"),
                        "execution_route": candidate.get("execution_route"),
                        "preferred_entry_shell": candidate.get("preferred_entry_shell"),
                    }
                    for candidate in selection.get("candidates") or []
                    if isinstance(candidate, dict)
                ],
            }
        evidence.append(item)
    return evidence


def _audit_models(conn: Any, run_id: str) -> list[str]:
    rows = _all(
        conn,
        """
        SELECT DISTINCT model_name
        FROM llm_call_audit
        WHERE source_kind = 'general_run' AND source_id = %s
        ORDER BY model_name
        """,
        (run_id,),
    )
    return [str(row["model_name"]) for row in rows]


def _assert_qwen(conn: Any, run_id: str) -> list[str]:
    models = _audit_models(conn, run_id)
    if EXPECTED_MODEL not in models:
        raise AssertionError(f"{EXPECTED_MODEL} audit missing for {run_id}: {models}")
    return models


def _default_agent_run(conn: Any, *, user_id: str, run_id: str) -> dict[str, Any]:
    run = _one(
        conn,
        """
        SELECT run_id, user_id, skill_id, skill_version_id, status, created_at,
               output_artifacts_json
        FROM general_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if run is None:
        raise AssertionError(f"missing explicit parent Run {run_id}")
    if (
        run["user_id"] != user_id
        or run["skill_id"] != DEFAULT_AGENT_SKILL_ID
        or run["skill_version_id"] != DEFAULT_AGENT_VERSION_ID
        or run["status"] != "success"
    ):
        raise AssertionError(f"explicit parent Run identity/status mismatch for {run_id}")
    return run


def _artifact_evidence(run: dict[str, Any]) -> list[dict[str, Any]]:
    artifacts = loads_json(run.get("output_artifacts_json"), [])
    evidence: list[dict[str, Any]] = []
    for artifact in artifacts if isinstance(artifacts, list) else []:
        relative_path = str(artifact.get("path") or artifact.get("name") or "")
        validation = validate_run_artifact_file(str(run["run_id"]), relative_path)
        stored_path = Path(str(artifact.get("stored_path") or ""))
        item = {
            "name": artifact.get("name"),
            "relative_path": relative_path,
            "stored_path": str(stored_path),
            "size_bytes": artifact.get("size_bytes"),
            "valid": validation.valid,
            "validation_reason": validation.reason,
            "sha256": hashlib.sha256(stored_path.read_bytes()).hexdigest() if stored_path.is_file() else None,
        }
        if stored_path.suffix.lower() in {".html", ".svg"} and stored_path.is_file():
            text = stored_path.read_text(encoding="utf-8", errors="replace")
            item["contains_svg"] = "<svg" in text.lower()
        evidence.append(item)
    return evidence


def _auto_child(
    conn: Any,
    *,
    user_id: str,
    parent_run_id: str,
    skill_id: str,
    version_id: str,
) -> dict[str, Any]:
    parent = _default_agent_run(conn, user_id=user_id, run_id=parent_run_id)
    children = _all(
        conn,
        """
        SELECT run_id, parent_run_id, skill_id, skill_version_id, status, created_at,
               output_artifacts_json
        FROM general_runs
        WHERE parent_run_id = %s
          AND user_id = %s
          AND skill_id = %s
          AND skill_version_id = %s
        ORDER BY created_at
        """,
        (parent_run_id, user_id, skill_id, version_id),
    )
    if len(children) != 1 or children[0]["status"] != "success":
        raise AssertionError(
            f"expected one successful exact child for {parent_run_id}/{skill_id}/{version_id}"
        )
    child = children[0]
    events = _events(conn, parent_run_id)
    _assert_no_synthetic_tool_calls(events, run_id=parent_run_id)
    run_started = _only_event(events, event_type="tool_call_started", tool="run_skill")
    run_finished = _only_event(events, event_type="tool_call_finished", tool="run_skill")
    if str((run_started.get("payload") or {}).get("args", {}).get("skill_id") or "") != skill_id:
        raise AssertionError(f"run_skill exact skill_id mismatch for {parent_run_id}")
    if int(run_finished["seq"]) <= int(run_started["seq"]):
        raise AssertionError(f"run_skill finish order mismatch for {parent_run_id}")
    list_finished = [
        event
        for event in _matching_tool_events(events, event_type="tool_call_finished", tool="list_skills")
        if int(event["seq"]) < int(run_started["seq"]) and bool((event.get("payload") or {}).get("ok"))
    ]
    if not list_finished:
        raise AssertionError(f"successful list_skills missing before run_skill for {parent_run_id}")
    delivered = max(list_finished, key=lambda event: int(event["seq"]))
    _assert_later_llm_round(
        events,
        after_seq=int(delivered["seq"]),
        before_seq=int(run_started["seq"]),
        run_id=parent_run_id,
    )
    artifacts = _artifact_evidence(child)
    if not artifacts or not all(item["valid"] for item in artifacts):
        raise AssertionError(f"valid Artifact missing for child {child['run_id']}")
    return {
        "parent_run_id": parent_run_id,
        "parent_created_at": parent["created_at"],
        "child_run_id": child["run_id"],
        "skill_id": child["skill_id"],
        "skill_version_id": child["skill_version_id"],
        "status": child["status"],
        "models": _assert_qwen(conn, parent_run_id),
        "protocol_events": _event_evidence(events),
        "artifacts": artifacts,
    }


def _selection(
    conn: Any,
    *,
    user_id: str,
    run_id: str,
    projection_by_id: dict[str, dict[str, Any]],
    expected_reason: str,
    expected_route: str,
    expected_count: int | None = None,
    minimum_count: int | None = None,
) -> dict[str, Any]:
    run = _default_agent_run(conn, user_id=user_id, run_id=run_id)
    events = _events(conn, run_id)
    _assert_no_synthetic_tool_calls(events, run_id=run_id)
    started = _only_event(events, event_type="tool_call_started", tool=SELECTION_TOOL)
    finished = _only_event(events, event_type="tool_call_finished", tool=SELECTION_TOOL)
    if int(finished["seq"]) <= int(started["seq"]) or not bool((finished.get("payload") or {}).get("ok")):
        raise AssertionError(f"successful selection completion missing for {run_id}")
    args = (started.get("payload") or {}).get("args") or {}
    reason = str(args.get("reason") or "")
    skill_ids = [str(value) for value in args.get("skill_ids") or []]
    if reason != expected_reason or len(skill_ids) != len(set(skill_ids)):
        raise AssertionError(f"selection reason/ids invalid for {run_id}")
    if expected_count is not None and len(skill_ids) != expected_count:
        raise AssertionError(f"selection candidate count mismatch for {run_id}")
    if minimum_count is not None and len(skill_ids) < minimum_count:
        raise AssertionError(f"selection candidate count below minimum for {run_id}")
    selection = (finished.get("payload") or {}).get("selection") or {}
    candidates = [candidate for candidate in selection.get("candidates") or [] if isinstance(candidate, dict)]
    result_ids = [str(candidate.get("skill_id") or "") for candidate in candidates]
    routes = [str(candidate.get("execution_route") or "") for candidate in candidates]
    if (
        str(selection.get("reason") or "") != expected_reason
        or result_ids != skill_ids
        or any(route != expected_route for route in routes)
    ):
        raise AssertionError(f"selection result does not match exact action for {run_id}")
    for skill_id, route in zip(result_ids, routes):
        projected = projection_by_id.get(skill_id)
        if projected is None or str(projected.get("execution_route") or "") != route:
            raise AssertionError(f"selection candidate is not in current canonical projection: {skill_id}")
    list_finished = [
        event
        for event in _matching_tool_events(events, event_type="tool_call_finished", tool="list_skills")
        if int(event["seq"]) < int(started["seq"]) and bool((event.get("payload") or {}).get("ok"))
    ]
    if not list_finished:
        raise AssertionError(f"successful list_skills missing before selection for {run_id}")
    delivered = max(list_finished, key=lambda event: int(event["seq"]))
    _assert_later_llm_round(
        events,
        after_seq=int(delivered["seq"]),
        before_seq=int(started["seq"]),
        run_id=run_id,
    )
    unexpected_started = [
        _tool_name(event)
        for event in events
        if event["event_type"] == "tool_call_started"
        and _tool_name(event) not in {"list_skills", SELECTION_TOOL}
    ]
    if unexpected_started:
        raise AssertionError(f"selection Run executed unrelated tools for {run_id}: {unexpected_started}")
    child_count = _one(
        conn,
        "SELECT COUNT(*) AS count FROM general_runs WHERE parent_run_id = %s",
        (run_id,),
    )
    if int((child_count or {}).get("count") or 0) != 0:
        raise AssertionError(f"selection Run unexpectedly created a child for {run_id}")
    return {
        "run_id": run_id,
        "created_at": run["created_at"],
        "status": run["status"],
        "reason": reason,
        "candidate_ids": skill_ids,
        "candidates": [
            {
                "skill_id": candidate.get("skill_id"),
                "skill_name": candidate.get("skill_name"),
                "execution_route": candidate.get("execution_route"),
                "preferred_entry_shell": candidate.get("preferred_entry_shell"),
            }
            for candidate in candidates
        ],
        "models": _assert_qwen(conn, run_id),
        "protocol_events": _event_evidence(events),
        "child_run_count": 0,
    }


def _requested_target(conn: Any, *, user_id: str, run_id: str) -> dict[str, Any]:
    run = _default_agent_run(conn, user_id=user_id, run_id=run_id)
    events = _events(conn, run_id)
    if any(_tool_name(event) == "list_skills" for event in events):
        raise AssertionError(f"requested-target Run performed discovery for {run_id}")
    started = _only_event(events, event_type="tool_call_started", tool="run_skill")
    finished = _only_event(events, event_type="tool_call_finished", tool="run_skill")
    if (
        (started.get("payload") or {}).get("synthetic_decision_source") != "requested_target"
        or (finished.get("payload") or {}).get("synthetic_decision_source") != "requested_target"
        or int(finished["seq"]) <= int(started["seq"])
    ):
        raise AssertionError(f"requested-target provenance/order mismatch for {run_id}")
    return {
        "run_id": run_id,
        "created_at": run["created_at"],
        "status": run["status"],
        "models": _assert_qwen(conn, run_id),
        "protocol_events": _event_evidence(events),
    }


def _native_after_discovery(conn: Any, *, user_id: str, run_id: str) -> dict[str, Any]:
    run = _default_agent_run(conn, user_id=user_id, run_id=run_id)
    events = _events(conn, run_id)
    _assert_no_synthetic_tool_calls(events, run_id=run_id)
    write_started = _matching_tool_events(events, event_type="tool_call_started", tool="write_file")
    write_diverted = [
        event
        for event in events
        if event["event_type"] == "capability_discovery_required"
        and _tool_name(event) == "write_file"
    ]
    write_finished = _matching_tool_events(events, event_type="tool_call_finished", tool="write_file")
    if len(write_started) < 2 or len(write_diverted) != 1 or len(write_finished) != 1:
        raise AssertionError(f"native discovery-guard shape mismatch for {run_id}")
    first_write = min(write_started, key=lambda event: int(event["seq"]))
    final_write = max(write_started, key=lambda event: int(event["seq"]))
    list_finished = [
        event
        for event in _matching_tool_events(events, event_type="tool_call_finished", tool="list_skills")
        if bool((event.get("payload") or {}).get("ok"))
    ]
    if len(list_finished) != 1:
        raise AssertionError(f"native discovery evidence needs one successful list_skills for {run_id}")
    delivered = list_finished[0]
    if not (
        int(first_write["seq"])
        < int(write_diverted[0]["seq"])
        < int(delivered["seq"])
        < int(final_write["seq"])
        < int(write_finished[0]["seq"])
    ):
        raise AssertionError(f"native discovery-guard event order mismatch for {run_id}")
    _assert_later_llm_round(
        events,
        after_seq=int(delivered["seq"]),
        before_seq=int(final_write["seq"]),
        run_id=run_id,
    )
    return {
        "run_id": run_id,
        "created_at": run["created_at"],
        "status": run["status"],
        "models": _assert_qwen(conn, run_id),
        "protocol_events": _event_evidence(events),
    }


def _unavailable_terminal(
    conn: Any,
    *,
    user_id: str,
    run_id: str,
    canary_skill_id: str,
    projection_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Verify the focused unavailable -> terminal chain without a production route."""

    canary = projection_by_id.get(canary_skill_id)
    if not isinstance(canary, dict):
        raise AssertionError(f"unavailable canary is missing from current projection: {canary_skill_id}")
    availability = canary.get("availability") if isinstance(canary.get("availability"), dict) else {}
    if availability.get("can_launch") is not True or availability.get("can_delegate") is not False:
        raise AssertionError(
            f"unavailable canary must remain launchable but non-delegatable: {canary_skill_id}"
        )

    run = _one(
        conn,
        """
        SELECT run_id, user_id, skill_id, skill_version_id, status, created_at, error_text,
               trace_json, agent_trace_json
        FROM general_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not run:
        raise AssertionError(f"missing unavailable terminal Run {run_id}")
    if (
        run["user_id"] != user_id
        or run["skill_id"] != DEFAULT_AGENT_SKILL_ID
        or run["skill_version_id"] != DEFAULT_AGENT_VERSION_ID
        or str(run.get("status") or "").lower() != "failed"
    ):
        raise AssertionError(f"unavailable terminal Run identity/status mismatch for {run_id}")

    events = _events(conn, run_id)
    _assert_no_synthetic_tool_calls(events, run_id=run_id)
    list_started = _matching_tool_events(events, event_type="tool_call_started", tool="list_skills")
    refinements = [
        event for event in events if event["event_type"] == "capability_discovery_refinement"
    ]
    list_failed = _matching_tool_events(events, event_type="tool_call_failed", tool="list_skills")
    if len(list_started) != 2 or len(refinements) != 1 or len(list_failed) != 1:
        raise AssertionError(
            f"expected two focused list_skills attempts, one refinement, and one terminal failure for {run_id}"
        )
    refinement_code = str((refinements[0].get("payload") or {}).get("code") or "")
    terminal_code = str((list_failed[0].get("payload") or {}).get("code") or "")
    if refinement_code != "capability_discovery_unavailable" or terminal_code != "capability_execution_unavailable":
        raise AssertionError(
            f"unexpected unavailable terminal code chain for {run_id}: "
            f"{[refinement_code, terminal_code]}"
        )
    started_names = [
        _tool_name(event)
        for event in events
        if event["event_type"] == "tool_call_started"
    ]
    if any(name != "list_skills" for name in started_names):
        raise AssertionError(f"unavailable terminal Run dispatched a non-discovery tool: {started_names}")
    if any(
        _tool_name(event) in {SELECTION_TOOL, "run_skill", "write_file", "execute_command"}
        for event in events
        if event["event_type"] == "tool_call_started"
    ):
        raise AssertionError(f"unavailable terminal Run created CTA/Child/native work: {run_id}")

    from app.services.trace_view_service import parse_general_run_trace_view

    agent_trace, _workflow_trace, _trace_version, _ecl, _grounding = parse_general_run_trace_view(run)
    terminal = agent_trace.get("terminal_result") if isinstance(agent_trace, dict) else None
    if not isinstance(terminal, dict) or terminal.get("code") != "capability_execution_unavailable":
        raise AssertionError(f"terminal_result trace missing unavailable code for {run_id}")
    if any(event["event_type"] == "completed" for event in events):
        raise AssertionError(f"unavailable terminal Run incorrectly emitted completed: {run_id}")
    return {
        "run_id": run_id,
        "created_at": run.get("created_at"),
        "status": run["status"],
        "canary_skill_id": canary_skill_id,
        "canary_availability": {
            "can_launch": availability.get("can_launch"),
            "can_delegate": availability.get("can_delegate"),
            "delegate_reason": availability.get("delegate_reason"),
        },
        "terminal_result": {
            "code": terminal.get("code"),
            "terminal": terminal.get("terminal"),
            "terminal_reason": terminal.get("terminal_reason"),
        },
        "models": _assert_qwen(conn, run_id),
        "protocol_events": _event_evidence(events),
    }


def collect(args: argparse.Namespace) -> dict[str, Any]:
    expected_versions = {
        args.ppt_version_id: args.ppt_skill_id,
        args.architecture_version_id: args.architecture_skill_id,
    }
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        versions = _all(
            conn,
            """
            SELECT skill_version_id, skill_id, is_published, validation_result,
                   runtime_status, default_agent_auto_select_enabled
            FROM skill_versions
            WHERE skill_version_id = ANY(%s)
            ORDER BY skill_version_id
            """,
            (list(expected_versions),),
        )
        if len(versions) != 2:
            raise AssertionError("exact canary Versions are missing")
        for version in versions:
            if version["skill_id"] != expected_versions[version["skill_version_id"]]:
                raise AssertionError("canary Skill/Version identity mismatch")
            if not version["is_published"] or not version["default_agent_auto_select_enabled"]:
                raise AssertionError("canary Version is not published and auto-select enabled")
            if str(version.get("validation_result") or "").lower() not in {"pass", "ok"}:
                raise AssertionError("canary Version validation is not pass/ok")
            if str(version.get("runtime_status") or "").lower() != "ready":
                raise AssertionError("canary Version runtime is not ready")

        published = _all(
            conn,
            """
            SELECT skill_id, skill_version_id
            FROM skill_versions
            WHERE skill_id = ANY(%s) AND is_published = 1
            ORDER BY skill_id, skill_version_id
            """,
            (list(expected_versions.values()),),
        )
        published_pairs = {(row["skill_id"], row["skill_version_id"]) for row in published}
        expected_pairs = {
            (args.ppt_skill_id, args.ppt_version_id),
            (args.architecture_skill_id, args.architecture_version_id),
        }
        if published_pairs != expected_pairs:
            raise AssertionError(f"unexpected published canary Versions: {sorted(published_pairs)}")

        enabled = _all(
            conn,
            """
            SELECT skill_id, skill_version_id
            FROM skill_versions
            WHERE default_agent_auto_select_enabled = TRUE
            ORDER BY skill_id, skill_version_id
            """,
        )
        enabled_pairs = {(row["skill_id"], row["skill_version_id"]) for row in enabled}
        if enabled_pairs != expected_pairs:
            raise AssertionError(f"unexpected enabled Versions: {sorted(enabled_pairs)}")

        projection = list_capability_library(
            conn,
            subject={"user_id": args.user_id, "role": "member"},
            page=1,
            page_size=10_000,
        )
        projection_by_id = {
            str(row.get("skill_id") or ""): row
            for row in projection.get("items") or []
            if isinstance(row, dict) and row.get("skill_id")
        }
        entry = projection_by_id.get(args.entry_shell_skill_id)
        if not entry or entry.get("execution_route") != "entry_shell":
            raise AssertionError("entry-shell canary is not projected as entry_shell")

        report = {
            "schema_version": SCHEMA_VERSION,
            "evidence_scope": "generated_runtime_only",
            "verdict": "PASS",
            "inputs": {
                "user_id": args.user_id,
                "ppt_parent_run_id": args.ppt_parent_run_id,
                "architecture_parent_run_id": args.architecture_parent_run_id,
                "ambiguous_selection_run_id": args.ambiguous_selection_run_id,
                "confirmation_selection_run_id": args.confirmation_selection_run_id,
                "entry_shell_selection_run_id": args.entry_shell_selection_run_id,
                "requested_target_run_id": args.requested_target_run_id,
                "native_after_discovery_run_id": args.native_after_discovery_run_id,
            },
            "default_agent_version_id": DEFAULT_AGENT_VERSION_ID,
            "enabled_versions": enabled,
            "published_versions": published,
            "version_facts": versions,
            "entry_shell_projection": {
                "skill_id": entry.get("skill_id"),
                "name": (entry.get("display") or {}).get("name"),
                "execution_route": entry.get("execution_route"),
                "preferred_entry_shell": entry.get("preferred_entry_shell"),
            },
            "auto_selection": {
                "pptx": _auto_child(
                    conn,
                    user_id=args.user_id,
                    parent_run_id=args.ppt_parent_run_id,
                    skill_id=args.ppt_skill_id,
                    version_id=args.ppt_version_id,
                ),
                "architecture": _auto_child(
                    conn,
                    user_id=args.user_id,
                    parent_run_id=args.architecture_parent_run_id,
                    skill_id=args.architecture_skill_id,
                    version_id=args.architecture_version_id,
                ),
            },
            "selection": {
                "ambiguous": _selection(
                    conn,
                    user_id=args.user_id,
                    run_id=args.ambiguous_selection_run_id,
                    projection_by_id=projection_by_id,
                    expected_reason="ambiguous",
                    expected_route="child_run",
                    minimum_count=2,
                ),
                "confirmation_required": _selection(
                    conn,
                    user_id=args.user_id,
                    run_id=args.confirmation_selection_run_id,
                    projection_by_id=projection_by_id,
                    expected_reason="confirmation_required",
                    expected_route="child_run",
                    expected_count=1,
                ),
                "entry_shell": _selection(
                    conn,
                    user_id=args.user_id,
                    run_id=args.entry_shell_selection_run_id,
                    projection_by_id=projection_by_id,
                    expected_reason="ambiguous",
                    expected_route="entry_shell",
                    minimum_count=2,
                ),
            },
            "unavailable_terminal": _unavailable_terminal(
                conn,
                user_id=args.user_id,
                run_id=args.unavailable_canary_run_id,
                canary_skill_id=args.unavailable_canary_skill_id,
                projection_by_id=projection_by_id,
            ),
            "requested_target": _requested_target(
                conn,
                user_id=args.user_id,
                run_id=args.requested_target_run_id,
            ),
            "native_after_discovery": _native_after_discovery(
                conn,
                user_id=args.user_id,
                run_id=args.native_after_discovery_run_id,
            ),
        }
        conn.rollback()
    return report


def _markdown(report: dict[str, Any]) -> str:
    ppt = report["auto_selection"]["pptx"]
    architecture = report["auto_selection"]["architecture"]
    selection = report["selection"]
    return "\n".join(
        [
            "# Default Agent capability decision runtime evidence",
            "",
            f"- Schema: `{report['schema_version']}`",
            f"- Scope: `{report['evidence_scope']}`",
            f"- Verdict: **{report['verdict']}**",
            f"- Enabled exact Versions: {len(report['enabled_versions'])}",
            f"- PPTX: parent `{ppt['parent_run_id']}`, child `{ppt['child_run_id']}`, Version `{ppt['skill_version_id']}`",
            f"- Architecture: parent `{architecture['parent_run_id']}`, child `{architecture['child_run_id']}`, Version `{architecture['skill_version_id']}`",
            f"- Ambiguous selection: `{selection['ambiguous']['run_id']}` → {len(selection['ambiguous']['candidate_ids'])} exact candidates",
            f"- Confirmation selection: `{selection['confirmation_required']['run_id']}` → `{selection['confirmation_required']['candidate_ids'][0]}`",
            f"- Entry Shell selection: `{selection['entry_shell']['run_id']}` → {len(selection['entry_shell']['candidate_ids'])} exact candidates",
            f"- Unavailable canary: `{report['unavailable_terminal']['run_id']}` → `{report['unavailable_terminal']['terminal_result']['code']}`",
            f"- Requested-target: `{report['requested_target']['run_id']}`",
            f"- Native-after-discovery: `{report['native_after_discovery']['run_id']}`",
            "",
            "The JSON sibling is generated only from read-only runtime, Version, projection, Artifact, event, and LLM-audit facts.",
            "Manual release, browser, PR, and test attestations are intentionally stored separately in `tasks/default-agent-capability-decision-release-attestation-2026-07-23.json`.",
            "",
        ]
    )


def main() -> int:
    args = _args()
    report = collect(args)
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "verdict": report["verdict"],
                "schema_version": report["schema_version"],
                "json": str(output),
                "markdown": str(output.with_suffix(".md")),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
