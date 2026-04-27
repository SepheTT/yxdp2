"""V2 declarative runner: finding + artifact side-effect handlers.

Mirrors the SQL contract of ``ReviewWorkflow._persist_findings`` while
assuming the worker has already populated ``current_case_skill_run`` on the
state. The evidence invariant is preserved: a non-insufficient_info finding
that carries no evidence is written with ``evidence_status='needs_evidence'``
(or ``blocked`` when explicitly flagged), so the existing UI filter
(``evidence_status <> 'blocked'``) hides black-box conclusions.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.core.database import execute, utc_now_iso
from app.graph.evidence_utils import is_valid_evidence_item


_INSUFFICIENT_TYPES = {"insufficient_info", "insufficient"}


def _has_anchorable_evidence(item: dict[str, Any]) -> bool:
    """A finding has anchorable evidence when at least one item is valid AND
    carries identifying coordinates (source_id or kb_chunk_id or chart_section_id
    or page_no/quote_text). ``evidence=[{}]`` and other empty placeholders
    intentionally do not count.
    """
    raw = item.get("evidence")
    if not isinstance(raw, list):
        return False
    for ev in raw:
        if not isinstance(ev, dict):
            continue
        if not is_valid_evidence_item(ev):
            continue
        anchor = (
            ev.get("source_id")
            or ev.get("source_chunk_id")
            or ev.get("kb_chunk_id")
            or ev.get("chart_section_id")
            or ev.get("chart_document_id")
        )
        page_or_quote = ev.get("page_no") or ev.get("quote_text") or ev.get("paragraph_id")
        if anchor or page_or_quote:
            return True
    return False


def _enforce_evidence_invariant(item: dict[str, Any]) -> dict[str, Any]:
    """Force the project invariant: a non-insufficient finding without
    *anchorable* evidence is blocked.

    V1 enforces this upstream in the bind_evidence graph node before findings
    reach _persist_findings. V2 pipelines may omit bind_evidence, so we apply
    the same rule here as a defense-in-depth before INSERT. The unified UI
    filter excludes ``evidence_status='blocked'`` (see load_review_findings),
    so this prevents black-box conclusions from leaking into the run detail.

    Empty placeholder evidence (e.g. ``evidence=[{}]``) does NOT satisfy the
    invariant; ``_has_anchorable_evidence`` requires a usable anchor so the
    downstream evidence_links INSERT is meaningful.

    Returns a new dict; never mutates the caller's payload.
    """
    enforced = dict(item)
    finding_type = str(enforced.get("finding_type") or "")
    has_evidence = _has_anchorable_evidence(enforced)
    is_observation = (
        enforced.get("source") == "ai_observation"
        or enforced.get("observation_unanchored")
    )
    if (
        not has_evidence
        and finding_type not in _INSUFFICIENT_TYPES
        and not is_observation
    ):
        enforced["blocked"] = True
    return enforced


def _evidence_status_for_finding(item: dict[str, Any]) -> str:
    if item.get("blocked", False):
        return "blocked"
    if _has_anchorable_evidence(item):
        return "anchored"
    if item.get("finding_type") in _INSUFFICIENT_TYPES:
        return "needs_evidence"
    if item.get("source") == "ai_observation" or item.get("observation_unanchored"):
        return "observation_unanchored"
    return "needs_evidence"


def _finding_payload(item: dict[str, Any]) -> dict[str, Any]:
    payload = dict(item)
    payload.pop("evidence", None)
    return payload


def _maybe_persist_rule_gate_qc_rows(
    conn: Any,
    state: dict[str, Any],
    persisted_findings: list[tuple[dict[str, Any], str]],
) -> None:
    """Bridge V2 persistence to ReviewWorkflow._persist_rule_gate_qc_rows.

    V1 writes ``suppressed_by_rule_gate=TRUE`` rows into ``qc_finding`` /
    ``qc_evidence`` / ``qc_finding_targets`` when chart_qc rule-gate v2 is
    enabled and the legacy compiler path is active. Reproducing those SQL
    blocks here would mean copy-pasting ~120 lines of class internals; we
    instead piggyback on the existing implementation by constructing a
    ReviewWorkflow shell (skipping the graph build) and calling the method
    directly.

    The method itself early-returns when settings disable the path
    (CHART_QC_RULE_GATE_V2 off, or CHART_QC_COMPILER == 'new_shadow'), so
    callers don't need to gate further.

    Note: do NOT short-circuit on empty ``persisted_findings`` here. V1's
    helper performs DELETEs against ``qc_finding`` /``qc_evidence`` /
    ``qc_finding_targets`` (rows where ``suppressed_by_rule_gate=TRUE``)
    *before* checking how many new rows to insert, so a retried run that
    yields zero findings still cleans up stale rule-gate rows from the
    previous attempt. Bailing out early would leave that stale state behind.

    Also note: do NOT swallow exceptions from the helper. V1's
    ``ReviewWorkflow._persist_findings`` calls this method directly without
    a try/except, so failures (Python errors, schema drift, signature
    mismatch) propagate to the caller. Swallowing here would let chart_qc
    runs report ``status='success'`` while qc_finding /qc_evidence /
    qc_finding_targets writes are silently dropped — exactly the kind of
    audit drift the rule_gate persistence is supposed to prevent. Letting
    the exception propagate triggers the worker's V2RunnerError isolation
    path, marking the case_skill_run failed (consistent with V1).
    """
    from app.graph.workflow import ReviewWorkflow

    workflow = ReviewWorkflow.__new__(ReviewWorkflow)
    workflow.conn = conn
    workflow._progress_callback = lambda *_a, **_kw: None
    workflow._persist_rule_gate_qc_rows(state, persisted_findings)


def persist_v2_findings(conn: Any, state: dict[str, Any]) -> int:
    """Persist findings + evidence_links for a single V2 declarative case_skill_run.

    Idempotent: any prior findings/evidence rows for this case_skill_run are
    cleared first so a retried V2 run does not double-count. Returns the
    number of finding rows written.
    """
    findings = state.get("findings") or []
    case_skill_run = state.get("current_case_skill_run") or {}
    case_skill_run_id = str(
        case_skill_run.get("case_skill_run_id")
        or state.get("current_case_skill_run_id")
        or ""
    ).strip()
    if not case_skill_run_id:
        raise RuntimeError("V2 finding persistence requires current_case_skill_run on state")
    capability_type = str(
        case_skill_run.get("capability_type")
        or state.get("current_capability_type")
        or "legacy_case_review"
    )
    run_id = str(state.get("run_id") or "").strip()
    if not run_id:
        raise RuntimeError("V2 finding persistence requires run_id on state")

    execute(
        conn,
        "DELETE FROM evidence_links WHERE finding_id IN (SELECT finding_id FROM findings WHERE case_skill_run_id = %s)",
        (case_skill_run_id,),
    )
    execute(
        conn,
        "DELETE FROM findings WHERE case_skill_run_id = %s",
        (case_skill_run_id,),
    )

    persisted_rows: list[tuple[dict[str, Any], str]] = []
    persisted = 0
    for raw_item in findings:
        if not isinstance(raw_item, dict):
            continue
        item = _enforce_evidence_invariant(raw_item)
        raw_finding_id = item.get("finding_id") or str(uuid.uuid4())
        finding_id = f"{case_skill_run_id}::{raw_finding_id}"
        execute(
            conn,
            """
            INSERT INTO findings(
              finding_id, run_id, finding_type, risk_level,
              trigger_conditions_json, reasoning_path, recommendation,
              confidence_score, blocked, case_skill_run_id, capability_type,
              source, evidence_status, severity, title, payload_json, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                finding_id,
                run_id,
                item.get("finding_type", "to_verify"),
                item.get("risk_level"),
                json.dumps(item.get("trigger_conditions", []), ensure_ascii=False),
                item.get("reasoning_path"),
                item.get("recommendation"),
                item.get("confidence_score"),
                1 if item.get("blocked", False) else 0,
                case_skill_run_id,
                str(item.get("capability_type") or capability_type),
                str(item.get("source") or item.get("finding_source") or "llm"),
                _evidence_status_for_finding(item),
                item.get("severity") or item.get("risk_level"),
                item.get("title") or item.get("finding_title") or item.get("summary"),
                json.dumps(_finding_payload(item), ensure_ascii=False),
                utc_now_iso(),
            ),
        )
        # Skip placeholder / invalid evidence dicts so we don't pollute
        # evidence_links with rows that have no usable anchor (which would
        # also throw off A/B evidence-key counts).
        evidence_rows = [
            ev
            for ev in item.get("evidence") or []
            if isinstance(ev, dict)
            and is_valid_evidence_item(ev)
            and (
                ev.get("source_id")
                or ev.get("source_chunk_id")
                or ev.get("kb_chunk_id")
                or ev.get("chart_section_id")
                or ev.get("chart_document_id")
                or ev.get("page_no")
                or ev.get("quote_text")
                or ev.get("paragraph_id")
            )
        ]
        for evidence_idx, evidence in enumerate(evidence_rows, start=1):
            evidence_id = f"{finding_id}::{evidence_idx}"
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, doc_title, doc_version,
                  page_no, paragraph_id, quote_text, source_scope,
                  source_kind, source_id, source_chunk_id, retrieval_score,
                  is_cross_domain, source_subkind, chart_document_id, chart_section_id,
                  kb_chunk_id, anchor_owner_kind, anchor_owner_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    evidence_id,
                    finding_id,
                    evidence.get("doc_title"),
                    evidence.get("doc_version"),
                    evidence.get("page_no"),
                    evidence.get("paragraph_id"),
                    evidence.get("quote_text"),
                    evidence.get("source_scope"),
                    evidence.get("source_kind"),
                    evidence.get("source_id"),
                    evidence.get("source_chunk_id"),
                    evidence.get("retrieval_score"),
                    bool(evidence.get("_cross_domain")),
                    evidence.get("source_subkind"),
                    evidence.get("chart_document_id"),
                    evidence.get("chart_section_id"),
                    evidence.get("kb_chunk_id") or evidence.get("source_chunk_id"),
                    "finding",
                    finding_id,
                    utc_now_iso(),
                ),
            )
        persisted += 1
        persisted_rows.append((item, finding_id))

    # Mirror ReviewWorkflow._persist_rule_gate_qc_rows for chart_qc legacy-compiler
    # paths so suppressed_by_rule_gate=TRUE rows still land in qc_finding /
    # qc_evidence / qc_finding_targets when CHART_QC_RULE_GATE_V2 is enabled.
    _maybe_persist_rule_gate_qc_rows(conn, state, persisted_rows)

    # Mirror ReviewWorkflow._persist_findings: also flush the aggregated /
    # missing-facts buckets onto review_runs so the V2 detail view + audit
    # show the same dual-track payload V1 emits.
    aggregated = state.get("aggregated_findings") or []
    missing_facts_raw = state.get("missing_facts_raw") or {}
    if aggregated or missing_facts_raw:
        execute(
            conn,
            "UPDATE review_runs SET aggregated_findings_json = %s, missing_facts_raw_json = %s WHERE run_id = %s",
            (
                json.dumps(aggregated, ensure_ascii=False, default=str),
                json.dumps(missing_facts_raw, ensure_ascii=False),
                run_id,
            ),
        )

    return persisted
