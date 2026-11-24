"""Display facts for a run the caller is already authorized to read."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, TypedDict

from app.core.database import fetch_all
from app.services.check_result_completion import ACTIVE, FAILED, is_check_result
from app.services.result_display import is_check_contract

ResultKind = Literal["check", "other", "unknown"]
ResultState = Literal["processing", "incomplete", "coverage_unknown", "complete", "unknown"]
_SUCCESS = {"success", "succeeded", "done", "completed"}
_INTERRUPTED = FAILED | {"partial_failed", "interrupted"}


class RunResultFacts(TypedDict):
    kind: ResultKind
    state: ResultState
    has_issues: bool
    needs_manual: bool
    can_claim_clear: bool


class BatchResultStatusItem(TypedDict):
    # None signifies unavailable/unverified facts; absence cannot prove coverage.
    facts: RunResultFacts | None
    # The caller has verified the live, started execution and the exact child binding.
    active_child: bool


def classify_run_result(
    contract: dict | None = None,
    report: dict | None = None,
    *,
    declared_kind: ResultKind | None = None,
) -> ResultKind:
    """Use the frozen contract or readable report; a completion summary is not a type."""
    contract = contract or {}
    if declared_kind == "other" or (isinstance(report, dict) and isinstance(report.get("record_writing"), dict)):
        return "other"
    if (declared_kind == "check" or is_check_contract(contract) or is_check_result(report)
            or contract.get("kind") == "check_items_report"
            or (isinstance(report, dict) and report.get("kind") == "document_sections/v1")):
        return "check"
    return "unknown"


def project_run_result_facts(
    status: str | None,
    kind: ResultKind,
    *,
    completion: Mapping | None = None,
    has_published_issues: bool = False,
) -> RunResultFacts:
    """The completion and issue flag must come from a trusted, reader-visible projection.

    A stored issue count alone does not indicate that an issue passed the publication gate.
    A historical processing summary alone does not indicate a live execution.
    """
    completion = completion or {}
    if completion.get("state") == "processing" and status not in ACTIVE:
        completion = {}
    saved_state = completion.get("state")
    state: ResultState = "unknown"
    if status in ACTIVE:
        state = "processing"
    elif status in _INTERRUPTED or (kind != "unknown" and saved_state == "incomplete"):
        state = "incomplete"
    elif status in _SUCCESS:
        if kind == "other":
            state = "complete"
        elif kind == "check" and saved_state in ("complete", "coverage_unknown"):
            state = saved_state

    return RunResultFacts(
        kind=kind,
        state=state,
        has_issues=kind == "check" and has_published_issues,
        needs_manual=kind == "check" and bool(completion.get("manual_count") or completion.get("manual")),
        can_claim_clear=kind == "check" and state == "complete"
        and completion.get("can_claim_clear") is True and completion.get("coverage_known") is not False
        and not has_published_issues
        and not (completion.get("issue_count") or completion.get("manual_count") or completion.get("manual")),
    )


def project_batch_result_facts(
    status: str | None, kind: ResultKind, items: Sequence[BatchResultStatusItem],
) -> RunResultFacts:
    """Aggregate the whole batch after per-item access and binding checks, before pagination."""
    visible = [item["facts"] for item in items if item["facts"] is not None]
    has_issues = kind == "check" and any(facts["has_issues"] for facts in visible)
    needs_manual = kind == "check" and any(
        facts["needs_manual"] or facts["state"] == "coverage_unknown" for facts in visible
    )
    all_complete = bool(items) and len(visible) == len(items) and all(
        facts["state"] == "complete" and facts["kind"] == kind for facts in visible
    )
    state: ResultState = "unknown"
    if status in ACTIVE or any(
        item["active_child"] and item["facts"] is not None and item["facts"]["state"] == "processing"
        for item in items
    ):
        state = "processing"
    elif status in _INTERRUPTED or any(facts["state"] in ("incomplete", "processing") for facts in visible):
        state = "incomplete"
    elif status in _SUCCESS:
        if all_complete:
            state = "complete"
        elif needs_manual:
            state = "coverage_unknown"
    return RunResultFacts(
        kind=kind,
        state=state,
        has_issues=has_issues,
        needs_manual=needs_manual,
        can_claim_clear=kind == "check" and state == "complete" and all(
            facts["can_claim_clear"] for facts in visible
        ) and not has_issues and not needs_manual,
    )


def read_batch_result_status_rows(conn, authorized_parent_ids: Sequence[str]) -> list[dict]:
    """Read small candidate rows in one query. Never serialize these rows to the reader.

    The parent ids have already passed the run ACL. The caller must still check per-item
    visibility and the frozen child version and object binding before using child facts.
    """
    if not authorized_parent_ids:
        return []
    return fetch_all(conn, """
        SELECT item.parent_run_id, item.item_index, item.profile, item.item_key,
               item.encounter_id, item.version_id, item.status AS item_status,
               link.requested_child_id, child.run_id AS child_run_id,
               child.skill_version_id AS child_skill_version_id,
               child.status AS child_status, child.started_at, child.ended_at,
               child.completion_state, child.completion_summary_json,
               binding.version_id AS child_record_version_id,
               child.options_json::jsonb->'_table_object_binding'->>'item_key' AS bound_item_key,
               child.options_json::jsonb->'_table_object_binding'->>'parent_run_id' AS bound_parent_run_id
          FROM workflow_v2_iteration_items AS item
          CROSS JOIN LATERAL (
              SELECT COALESCE(item.child_run_id,
                  CASE WHEN item.profile = 'user_table_review/v1' THEN COALESCE(
                      item.result_json::jsonb->'result'->>'child_run_id',
                      item.result_json::jsonb->'child_run'->>'run_id') END) AS requested_child_id
          ) AS link
          LEFT JOIN general_runs AS child
                 ON child.parent_run_id = item.parent_run_id AND child.run_id = link.requested_child_id
          LEFT JOIN encounter_run_bindings AS binding ON binding.run_id = child.run_id
         WHERE item.parent_run_id = ANY(%s)
           AND item.profile IN ('encounter_batch_v1', 'user_table_review/v1')
         ORDER BY item.parent_run_id, item.item_index
    """, (list(authorized_parent_ids),))
