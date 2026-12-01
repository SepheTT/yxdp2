"""Display facts for a run the caller is already authorized to read."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, TypedDict
from typing_extensions import NotRequired

from app.core.database import fetch_all
from app.services.check_result_completion import ACTIVE, FAILED, is_check_result, question_report
from app.services.result_display import is_check_contract, status_labels

ResultKind = Literal["check", "other", "unknown"]
ResultState = Literal["processing", "incomplete", "coverage_unknown", "complete", "unknown"]
RunResultStatusKey = Literal["running", "issue", "unfinished", "manual", "clear", "completed"]
RunResultStatusFilter = RunResultStatusKey | Literal["attention"]
_SUCCESS = {"success", "succeeded", "done", "completed"}
_INTERRUPTED = FAILED | {"partial_failed", "interrupted"}


class RunResultFacts(TypedDict):
    kind: ResultKind
    state: ResultState
    has_issues: bool
    needs_manual: bool
    can_claim_clear: bool
    summary: NotRequired[str]
    status_key: NotRequired[RunResultStatusKey | None]
    labels: NotRequired[dict[str, str]]


def run_status_labels(labels=None):
    words = status_labels(labels)
    return dict(issue=words['issue'], manual=words['manual_required'], unfinished=words['not_checked'],
                clear=words['no_concern'])


def get_run_result_status_key(status: str | None, facts: Mapping | None = None) -> RunResultStatusKey | None:
    """Badge priority for the saved read projection and its server-side filters."""
    if status not in ACTIVE and status not in _SUCCESS and status not in _INTERRUPTED:
        return None
    facts = facts or {}
    kind, state = facts.get("kind"), facts.get("state")
    if status in ACTIVE or state == "processing":
        return "running"
    if kind == "check" and facts.get("has_issues") is True:
        return "issue"
    if status in _INTERRUPTED or state == "incomplete":
        return "unfinished"
    if facts.get("needs_manual") is True or kind == "check" and state == "coverage_unknown":
        return "manual"
    if kind == "check" and state == "complete" and facts.get("can_claim_clear") is True:
        return "clear"
    return "completed"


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
    version: dict | None = None,
) -> ResultKind:
    """Use the frozen contract or readable report; a completion summary is not a type."""
    contract = contract or {}
    if declared_kind == "other" or (isinstance(report, dict) and (
        isinstance(report.get("record_writing"), dict) or question_report(report, version)
    )):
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
    author_completion: Mapping | None = None,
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

    author_completion = author_completion or {}
    # The completion counts reasons, including gaps with no reviewable item.
    # Keep the manual status here. Item review owns the only visible count.
    author_reason_count = author_completion.get("manual_count")
    has_author_reasons = type(author_reason_count) is int and author_reason_count > 0
    author_manual = (kind == "other" and state == "complete"
        and author_completion.get("state") in ("complete", "coverage_unknown")
        and (has_author_reasons or author_completion.get("needs_manual") is True))
    return RunResultFacts(
        kind=kind,
        state=state,
        has_issues=kind == "check" and has_published_issues,
        needs_manual=author_manual or kind == "check" and bool(completion.get("manual_count") or completion.get("manual")),
        can_claim_clear=kind == "check" and state == "complete"
        and completion.get("can_claim_clear") is True and completion.get("coverage_known") is not False
        and not has_published_issues
        and not (completion.get("issue_count") or completion.get("manual_count") or completion.get("manual")),
    )


def project_batch_result_facts(
    status: str | None, kind: ResultKind, items: Sequence[BatchResultStatusItem],
    *,
    expected_count: int | None = None,
    result_source: Literal["candidate", "formal_detail"] = "candidate",
) -> RunResultFacts:
    """Candidate rows only establish parent execution status.

    Use formal_detail only after per-item authorization, binding and evidence
    checks. Pass the frozen expected count, never the length of the rows read.
    """
    if result_source != "formal_detail":
        facts = project_run_result_facts(status, kind)
        if status in _SUCCESS:
            facts["state"] = "unknown"
        return facts

    visible = [item["facts"] for item in items if item["facts"] is not None]
    has_issues = kind == "check" and any(facts["has_issues"] for facts in visible)
    needs_manual = kind == "check" and any(
        facts["needs_manual"] or facts["state"] == "coverage_unknown" for facts in visible
    )
    all_complete = (
        type(expected_count) is int and expected_count > 0
        and len(items) == len(visible) == expected_count
        and all(facts["state"] == "complete" and facts["kind"] == kind for facts in visible)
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

    The parent ids have already passed the run ACL. The completion summary is
    not a publication receipt. The frozen expected count is independent of the ledger.
    """
    if not authorized_parent_ids:
        return []
    return fetch_all(conn, """
        SELECT item.parent_run_id, item.item_index, item.profile, item.item_key,
               CASE
                   WHEN item.profile = 'encounter_batch_v1'
                    AND jsonb_typeof(frozen.inputs #> '{_batch_check,inputs,encounters}') = 'array'
                   THEN to_jsonb(jsonb_array_length(frozen.inputs #> '{_batch_check,inputs,encounters}'))
                   WHEN item.profile = 'user_table_review/v1' THEN frozen.inputs #> '{_table_review,item_count}'
               END AS expected_count,
               item.encounter_id, item.version_id, item.status AS item_status,
               link.requested_child_id, child.run_id AS child_run_id,
               child.skill_version_id AS child_skill_version_id,
               child.status AS child_status, child.started_at, child.ended_at,
               child.completion_state, child.completion_summary_json,
               binding.version_id AS child_record_version_id,
               child.options_json::jsonb->'_table_object_binding'->>'item_key' AS bound_item_key,
               child.options_json::jsonb->'_table_object_binding'->>'parent_run_id' AS bound_parent_run_id
          FROM workflow_v2_iteration_items AS item
          JOIN general_runs AS parent ON parent.run_id = item.parent_run_id
          CROSS JOIN LATERAL (SELECT parent.inputs_json::jsonb AS inputs) AS frozen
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
