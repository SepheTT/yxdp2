#!/usr/bin/env python3
"""Thin, read-only evidence collector for Default Agent capability decisions."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from app.core.database import get_conn, loads_json
from app.services.artifact_file_validation import validate_run_artifact_file
from app.services.capability_library_service import list_capability_library
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--ppt-skill-id", required=True)
    parser.add_argument("--ppt-version-id", required=True)
    parser.add_argument("--architecture-skill-id", required=True)
    parser.add_argument("--architecture-version-id", required=True)
    parser.add_argument("--entry-shell-skill-id", required=True)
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
        SELECT seq, event_type, status, label, payload_json
        FROM general_run_events
        WHERE run_id = %s
        ORDER BY seq
        """,
        (run_id,),
    )
    for row in rows:
        row["payload"] = loads_json(row.pop("payload_json", None), {})
    return rows


def _tool_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "seq": row["seq"],
            "event_type": row["event_type"],
            "status": row["status"],
            "tool": str((row.get("payload") or {}).get("tool") or ""),
            "synthetic_decision_source": (row.get("payload") or {}).get("synthetic_decision_source"),
        }
        for row in events
        if row["event_type"] in {"tool_call_started", "tool_call_finished", "tool_call_failed"}
    ]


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


def _latest_auto_child(
    conn: Any,
    *,
    user_id: str,
    skill_id: str,
    version_id: str,
) -> dict[str, Any]:
    child = _one(
        conn,
        """
        SELECT child.run_id, child.parent_run_id, child.skill_id, child.skill_version_id,
               child.status, child.created_at, child.output_artifacts_json
        FROM general_runs child
        JOIN general_runs parent ON parent.run_id = child.parent_run_id
        WHERE child.user_id = %s
          AND child.skill_id = %s
          AND child.skill_version_id = %s
          AND child.status = 'success'
          AND parent.skill_id = %s
          AND parent.skill_version_id = %s
        ORDER BY child.created_at DESC
        LIMIT 1
        """,
        (user_id, skill_id, version_id, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID),
    )
    if child is None:
        raise AssertionError(f"missing successful child evidence for {skill_id}/{version_id}")
    parent_id = str(child["parent_run_id"])
    events = _events(conn, parent_id)
    tools = _tool_events(events)
    list_seqs = [row["seq"] for row in tools if row["event_type"] == "tool_call_finished" and row["tool"] == "list_skills"]
    run_seqs = [row["seq"] for row in tools if row["event_type"] == "tool_call_started" and row["tool"] == "run_skill"]
    if not list_seqs or not run_seqs or min(run_seqs) <= max(list_seqs):
        raise AssertionError(f"list -> next round -> run_skill order missing for {parent_id}")
    models = _audit_models(conn, parent_id)
    if "qwen3.6-27b" not in models:
        raise AssertionError(f"qwen3.6-27b audit missing for {parent_id}: {models}")
    artifacts = _artifact_evidence(child)
    if not artifacts or not all(item["valid"] for item in artifacts):
        raise AssertionError(f"valid Artifact missing for child {child['run_id']}")
    return {
        "parent_run_id": parent_id,
        "child_run_id": child["run_id"],
        "skill_id": child["skill_id"],
        "skill_version_id": child["skill_version_id"],
        "status": child["status"],
        "models": models,
        "tool_events": tools,
        "artifacts": artifacts,
    }


def _latest_event_run(
    conn: Any,
    *,
    user_id: str,
    marker: str,
    matches: Callable[[list[dict[str, Any]]], bool],
) -> dict[str, Any]:
    rows = _all(
        conn,
        """
        SELECT DISTINCT r.run_id, r.status, r.created_at
        FROM general_runs r
        JOIN general_run_events e ON e.run_id = r.run_id
        WHERE r.user_id = %s
          AND r.skill_id = %s
          AND r.status = 'success'
          AND (
            e.payload_json LIKE %s
            OR COALESCE(r.agent_trace_json, '') LIKE %s
            OR COALESCE(r.trace_json, '') LIKE %s
          )
        ORDER BY r.created_at DESC
        LIMIT 50
        """,
        (
            user_id,
            DEFAULT_AGENT_SKILL_ID,
            f"%{marker}%",
            f"%{marker}%",
            f"%{marker}%",
        ),
    )
    for row in rows:
        events = _events(conn, str(row["run_id"]))
        tools = _tool_events(events)
        if matches(tools):
            models = _audit_models(conn, str(row["run_id"]))
            if "qwen3.6-27b" not in models:
                continue
            return {
                **row,
                "models": models,
                "tool_events": tools,
            }
    raise AssertionError(f"missing structurally valid event evidence for marker {marker}")


def _ordered_tool_events(
    tools: list[dict[str, Any]],
    expected: list[tuple[str, str]],
) -> bool:
    position = -1
    for event_type, tool_name in expected:
        match = next(
            (
                index
                for index, row in enumerate(tools)
                if index > position and row["event_type"] == event_type and row["tool"] == tool_name
            ),
            None,
        )
        if match is None:
            return False
        position = match
    return True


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
        entry = next(
            (row for row in projection.get("items") or [] if row.get("skill_id") == args.entry_shell_skill_id),
            None,
        )
        if not entry or entry.get("execution_route") != "entry_shell":
            raise AssertionError("entry-shell canary is not projected as entry_shell")

        report = {
            "verdict": "PASS",
            "user_id": args.user_id,
            "default_agent_version_id": DEFAULT_AGENT_VERSION_ID,
            "enabled_versions": enabled,
            "published_versions": published,
            "version_facts": versions,
            "entry_shell": {
                "skill_id": entry.get("skill_id"),
                "name": (entry.get("display") or {}).get("name"),
                "execution_route": entry.get("execution_route"),
                "preferred_entry_shell": entry.get("preferred_entry_shell"),
            },
            "auto_selection": {
                "pptx": _latest_auto_child(
                    conn,
                    user_id=args.user_id,
                    skill_id=args.ppt_skill_id,
                    version_id=args.ppt_version_id,
                ),
                "architecture": _latest_auto_child(
                    conn,
                    user_id=args.user_id,
                    skill_id=args.architecture_skill_id,
                    version_id=args.architecture_version_id,
                ),
            },
            "selection": _latest_event_run(
                conn,
                user_id=args.user_id,
                marker="plain_text_candidate_names",
                matches=lambda tools: _ordered_tool_events(
                    tools,
                    [
                        ("tool_call_finished", "list_skills"),
                        ("tool_call_started", "request_skill_selection"),
                        ("tool_call_finished", "request_skill_selection"),
                    ],
                ),
            ),
            "entry_shell_selection": _latest_event_run(
                conn,
                user_id=args.user_id,
                marker='"execution_route": "entry_shell"',
                matches=lambda tools: _ordered_tool_events(
                    tools,
                    [
                        ("tool_call_finished", "list_skills"),
                        ("tool_call_started", "request_skill_selection"),
                        ("tool_call_finished", "request_skill_selection"),
                    ],
                ),
            ),
            "requested_target": _latest_event_run(
                conn,
                user_id=args.user_id,
                marker='"synthetic_decision_source": "requested_target"',
                matches=lambda tools: any(
                    row["event_type"] == "tool_call_started"
                    and row["tool"] == "run_skill"
                    and row["synthetic_decision_source"] == "requested_target"
                    for row in tools
                )
                and not any(row["tool"] == "list_skills" for row in tools),
            ),
            "native_after_discovery": _latest_event_run(
                conn,
                user_id=args.user_id,
                marker="capability_discovery_required",
                matches=lambda tools: _ordered_tool_events(
                    tools,
                    [
                        ("tool_call_failed", "write_file"),
                        ("tool_call_finished", "list_skills"),
                        ("tool_call_started", "write_file"),
                        ("tool_call_finished", "write_file"),
                    ],
                ),
            ),
        }
        conn.rollback()
    return report


def _markdown(report: dict[str, Any]) -> str:
    ppt = report["auto_selection"]["pptx"]
    architecture = report["auto_selection"]["architecture"]
    return "\n".join(
        [
            "# Default Agent capability decision evidence",
            "",
            f"- Verdict: **{report['verdict']}**",
            f"- Enabled exact Versions: {len(report['enabled_versions'])}",
            f"- PPTX: parent `{ppt['parent_run_id']}`, child `{ppt['child_run_id']}`, Version `{ppt['skill_version_id']}`",
            f"- Architecture: parent `{architecture['parent_run_id']}`, child `{architecture['child_run_id']}`, Version `{architecture['skill_version_id']}`",
            f"- Selection CTA parent: `{report['selection']['run_id']}`",
            f"- Entry Shell CTA parent: `{report['entry_shell_selection']['run_id']}`",
            f"- Requested-target parent: `{report['requested_target']['run_id']}`",
            f"- Native-after-discovery parent: `{report['native_after_discovery']['run_id']}`",
            f"- Entry Shell: `{report['entry_shell']['skill_id']}` → `{report['entry_shell']['preferred_entry_shell']}`",
            "",
            "The JSON sibling contains exact tool order, model audit, Artifact validation, SHA-256, Version facts, and enabled-state evidence.",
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
    print(json.dumps({"verdict": report["verdict"], "json": str(output), "markdown": str(output.with_suffix('.md'))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
