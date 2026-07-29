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
        page_or_quote = ev.get("page_no") or ev.get("page_number") or ev.get("quote_text") or ev.get("paragraph_id")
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


def _text(*values: Any) -> str | None:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return None


def _iter_trigger_dicts(item: dict[str, Any]):
    trigger_conditions = item.get("trigger_conditions")
    if isinstance(trigger_conditions, dict):
        yield trigger_conditions
    elif isinstance(trigger_conditions, list):
        for trigger in trigger_conditions:
            if isinstance(trigger, dict):
                yield trigger


def _rule_code_for_finding(item: dict[str, Any]) -> str:
    for key in ("_checkpoint_id", "rule_code", "checkpoint_id", "rule_id"):
        value = _text(item.get(key))
        if value:
            return value
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    for key in ("rule_code", "checkpoint_id", "rule_id", "_checkpoint_id"):
        value = _text(payload.get(key))
        if value:
            return value
    for trigger in _iter_trigger_dicts(item):
        for key in ("checkpoint_id", "rule_code", "rule_id"):
            value = _text(trigger.get(key))
            if value:
                return value
    return _text(item.get("finding_id")) or "unknown"


def _rule_name_for_finding(item: dict[str, Any]) -> str | None:
    value = _text(item.get("rule_name"), item.get("checkpoint_title"))
    if value:
        return value
    for trigger in _iter_trigger_dicts(item):
        value = _text(trigger.get("title"), trigger.get("rule_name"))
        if value:
            return value
    return _text(item.get("title"), item.get("finding_title"))


def _valid_evidence_rows(item: dict[str, Any]) -> list[dict[str, Any]]:
    return [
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
            or ev.get("page_number")
            or ev.get("quote_text")
            or ev.get("paragraph_id")
        )
    ]


def _first_anchor(item: dict[str, Any], evidence_rows: list[dict[str, Any]]) -> dict[str, Any]:
    for evidence in evidence_rows:
        if any(
            evidence.get(key)
            for key in ("source_file_id", "chart_document_id", "chart_section_id")
        ):
            return evidence
    return {}


def _qc_status_for_finding(item: dict[str, Any]) -> str:
    status = str(item.get("status") or "").strip().lower()
    if status in {"pass", "fail", "na", "blocked"}:
        return status
    finding_type = str(item.get("finding_type") or "").strip().lower()
    if item.get("blocked", False) or _evidence_status_for_finding(item) == "blocked":
        return "blocked"
    if finding_type in _INSUFFICIENT_TYPES:
        return "blocked"
    if finding_type in {"ok", "pass", "normal", "no_issue", "reasonable"}:
        return "pass"
    if finding_type in {"na", "not_applicable", "not_applicable_info"}:
        return "na"
    return "fail"


def _qc_type_for_finding(item: dict[str, Any]) -> str:
    value = _text(item.get("qc_type"), item.get("rule_family"))
    if value:
        return value
    rule_code = _rule_code_for_finding(item).lower()
    if rule_code.startswith("er-") or "cross" in rule_code:
        return "cross_document_qc"
    if rule_code.startswith("wr-") or rule_code.startswith("fr-"):
        return "form_qc"
    return "content_qc"


def _is_rule_gate_suppressed(item: dict[str, Any]) -> bool:
    return item.get("_suppressed_by_rule_gate") is True or item.get("suppressed_by_rule_gate") is True


def _cleanup_chart_qc_primary_projection(conn: Any, case_skill_run_id: str, run_id: str) -> None:
    execute(
        conn,
        """
        DELETE FROM qc_evidence
        WHERE qc_finding_id IN (
          SELECT qc_finding_id FROM qc_finding
          WHERE qc_run_id = %s
            AND COALESCE(finding_payload->>'_v2_projection_source', '') = 'generic_findings'
        )
        """,
        (case_skill_run_id,),
    )
    execute(
        conn,
        """
        DELETE FROM qc_finding_targets
        WHERE qc_finding_id IN (
          SELECT qc_finding_id FROM qc_finding
          WHERE qc_run_id = %s
            AND COALESCE(finding_payload->>'_v2_projection_source', '') = 'generic_findings'
        )
        """,
        (case_skill_run_id,),
    )
    execute(
        conn,
        """
        DELETE FROM qc_finding
        WHERE qc_run_id = %s
          AND COALESCE(finding_payload->>'_v2_projection_source', '') = 'generic_findings'
        """,
        (case_skill_run_id,),
    )
    execute(
        conn,
        "DELETE FROM qc_projection_manifest WHERE review_run_id = %s AND kind = 'primary'",
        (run_id,),
    )


def _persist_chart_qc_primary_projection(
    conn: Any,
    state: dict[str, Any],
    persisted_findings: list[tuple[dict[str, Any], str]],
) -> None:
    case_skill_run = state.get("current_case_skill_run") or {}
    capability_type = str(
        case_skill_run.get("capability_type")
        or state.get("current_capability_type")
        or ""
    ).strip()
    if capability_type != "chart_qc":
        return
    case_skill_run_id = str(
        case_skill_run.get("case_skill_run_id")
        or state.get("current_case_skill_run_id")
        or ""
    ).strip()
    run_id = str(state.get("run_id") or "").strip()
    if not case_skill_run_id or not run_id:
        return

    _cleanup_chart_qc_primary_projection(conn, case_skill_run_id, run_id)

    now = utc_now_iso()
    finding_ids: list[str] = []
    evidence_ids: list[str] = []
    for item, qc_finding_id in persisted_findings:
        if _is_rule_gate_suppressed(item):
            continue
        evidence_rows = _valid_evidence_rows(item)
        anchor = _first_anchor(item, evidence_rows)
        chart_document_id = _text(
            item.get("chart_document_id"),
            item.get("_chart_document_id"),
            anchor.get("chart_document_id"),
        )
        chart_section_id = _text(
            item.get("chart_section_id"),
            item.get("_chart_section_id"),
            item.get("section_id"),
            item.get("_section_id"),
            anchor.get("chart_section_id"),
        )
        source_file_id = _text(
            item.get("source_file_id"),
            item.get("_source_file_id"),
            anchor.get("source_file_id"),
        )
        subject_ref = _text(
            item.get("subject_ref"),
            chart_section_id,
            chart_document_id,
            source_file_id,
            item.get("finding_id"),
        )
        payload = _finding_payload(item)
        payload["_v2_projection_source"] = "generic_findings"
        payload["_generic_finding_id"] = qc_finding_id
        execute(
            conn,
            """
            INSERT INTO qc_finding(
              qc_finding_id, qc_run_id, review_run_id, qc_type,
              rule_id, rule_code, rule_name, rule_summary,
              subject_type, subject_ref, chart_document_id, chart_section_id,
              source_file_id, bundle_fingerprint, severity, status,
              verifier_status, suppressed_reason, finding_title, finding_detail,
              recommended_action, confidence, pre_suppress_finding_type,
              suppressed_original_reasoning_path, suppressed_original_conclusion,
              suppressed_original_recommendation, suppressed_by_rule_gate,
              finding_payload, created_at, updated_at
            ) VALUES (
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s, %s,
              %s, %s,
              %s, %s,
              %s::jsonb, %s, %s
            )
            """,
            (
                qc_finding_id,
                case_skill_run_id,
                run_id,
                _qc_type_for_finding(item),
                None,
                _rule_code_for_finding(item),
                _rule_name_for_finding(item),
                item.get("rule_summary"),
                _text(item.get("subject_type"), "document"),
                subject_ref,
                chart_document_id,
                chart_section_id,
                source_file_id,
                item.get("bundle_fingerprint"),
                _text(item.get("severity"), item.get("risk_level")),
                _qc_status_for_finding(item),
                _text(item.get("verifier_status"), "confirmed"),
                item.get("suppressed_reason"),
                _text(item.get("title"), item.get("finding_title"), item.get("summary"), item.get("conclusion")),
                item.get("reasoning_path"),
                item.get("recommendation"),
                item.get("confidence_score"),
                None,
                None,
                None,
                None,
                False,
                json.dumps(payload, ensure_ascii=False, default=str),
                now,
                now,
            ),
        )
        finding_ids.append(qc_finding_id)
        for evidence_idx, evidence in enumerate(evidence_rows, start=1):
            qc_evidence_id = f"{qc_finding_id}::qcev::{evidence_idx}"
            evidence_ids.append(qc_evidence_id)
            execute(
                conn,
                """
                INSERT INTO qc_evidence(
                  qc_evidence_id, qc_finding_id, source_file_id,
                  chart_document_id, chart_section_id, source_kind,
                  source_id, source_chunk_id, source_parse_run_id, page_number, quote_text,
                  evidence_payload, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                (
                    qc_evidence_id,
                    qc_finding_id,
                    _text(evidence.get("source_file_id"), source_file_id),
                    _text(evidence.get("chart_document_id"), chart_document_id),
                    _text(evidence.get("chart_section_id"), evidence.get("_chart_section_id"), chart_section_id),
                    evidence.get("source_kind"),
                    evidence.get("source_id"),
                    evidence.get("source_chunk_id") or evidence.get("kb_chunk_id"),
                    _qc_evidence_parse_run(evidence),
                    evidence.get("page_number") or evidence.get("page_no"),
                    evidence.get("quote_text") or evidence.get("quote"),
                    json.dumps(_qc_evidence_payload(evidence), ensure_ascii=False, default=str),
                    now,
                ),
            )
        targets = item.get("qc_finding_targets") or item.get("targets") or []
        if not isinstance(targets, list) or not targets:
            targets = [
                {
                    "chart_document_id": chart_document_id,
                    "chart_section_id": chart_section_id,
                    "source_file_id": source_file_id,
                    "target_role": "primary",
                }
            ]
        for target_idx, target in enumerate(targets, start=1):
            if not isinstance(target, dict):
                continue
            target_chart_document_id = _text(target.get("chart_document_id"), target.get("_chart_document_id"), chart_document_id)
            target_chart_section_id = _text(
                target.get("chart_section_id"),
                target.get("_chart_section_id"),
                target.get("section_id"),
                target.get("_section_id"),
                chart_section_id,
            )
            target_source_file_id = _text(target.get("source_file_id"), target.get("_source_file_id"), source_file_id)
            if not any((target_chart_document_id, target_chart_section_id, target_source_file_id)):
                continue
            execute(
                conn,
                """
                INSERT INTO qc_finding_targets(
                  qc_finding_target_id, qc_finding_id, chart_document_id,
                  chart_section_id, source_file_id, target_role,
                  target_payload, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                (
                    f"{qc_finding_id}::target::{target_idx}",
                    qc_finding_id,
                    target_chart_document_id,
                    target_chart_section_id,
                    target_source_file_id,
                    _text(target.get("target_role"), target.get("role"), "primary"),
                    json.dumps(target, ensure_ascii=False, default=str),
                    now,
                ),
            )

    execute(
        conn,
        """
        INSERT INTO qc_projection_manifest(
          review_run_id, kind, last_qc_run_id,
          projected_finding_ids, projected_evidence_ids
        ) VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)
        ON CONFLICT (review_run_id, kind) DO UPDATE SET
          last_qc_run_id = EXCLUDED.last_qc_run_id,
          projected_finding_ids = EXCLUDED.projected_finding_ids,
          projected_evidence_ids = EXCLUDED.projected_evidence_ids,
          projected_at = now()
        """,
        (
            run_id,
            "primary",
            case_skill_run_id,
            json.dumps(finding_ids, ensure_ascii=False),
            json.dumps(evidence_ids, ensure_ascii=False),
        ),
    )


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
        evidence_rows = _valid_evidence_rows(item)
        for evidence_idx, evidence in enumerate(evidence_rows, start=1):
            provenance = evidence.get("provenance")
            if str(evidence.get("source_kind") or "").strip().lower() == "table_cell":
                if str(evidence.get("source_scope") or "").strip().lower() != "case":
                    continue
                if not isinstance(provenance, dict):
                    continue
            from app.services.evidence_version_anchor import anchored_values

            # D11: anchor the parse version and fail closed on conflicting ids.
            source_parse_run_id, version_anchor = anchored_values(evidence)
            if version_anchor:
                provenance = {**(provenance if isinstance(provenance, dict) else {}), **version_anchor}
            provenance_json = json.dumps(provenance, ensure_ascii=False) if isinstance(provenance, dict) else None
            evidence_id = f"{finding_id}::{evidence_idx}"
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, doc_title, doc_version,
                  page_no, paragraph_id, quote_text, source_scope,
                  source_kind, source_id, source_chunk_id, retrieval_score,
                  is_cross_domain, source_subkind, chart_document_id, chart_section_id,
                  kb_chunk_id, source_parse_run_id, provenance_json,
                  anchor_owner_kind, anchor_owner_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    source_parse_run_id,
                    provenance_json,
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
    _persist_chart_qc_primary_projection(conn, state, persisted_rows)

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


def _qc_evidence_parse_run(evidence: dict) -> str | None:
    """D11: pin the parse version behind a qc_evidence row (None for non-KB)."""
    from app.services.evidence_version_anchor import anchored_values

    if not isinstance(evidence, dict):
        return None
    parse_run_id, _ = anchored_values(evidence)
    return parse_run_id


def _qc_evidence_payload(evidence: dict, source: dict | None = None) -> dict:
    """Mirror the version anchor into evidence_payload so previews stay exact."""
    from app.services.evidence_version_anchor import version_provenance

    if not isinstance(evidence, dict):
        return evidence
    anchor = version_provenance(source if isinstance(source, dict) else evidence)
    return {**evidence, **anchor} if anchor else evidence
