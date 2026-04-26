"""Pure catalog verifier for Chart QC Phase C.2 shadow rows."""
from __future__ import annotations

from typing import Any
import traceback

from app.qc_verifier import _actions as actions
from app.qc_verifier.er34_evaluator import evaluate_er34_with_subtype
from app.qc_verifier.fingerprint import (
    compute_bundle_fingerprint,
    compute_finding_fingerprint,
    compute_synth_qc_finding_id,
)
from app.qc_verifier.quote_matcher import match_quote_anchors, normalize_quote_text
from app.qc_verifier.verdict_mapping import (
    map_content_verifier_outcome,
    map_cross_verifier_outcome,
    map_formal_checker_outcome,
)


VERIFIER_VERSION = "catalog_verifier_v1"
QC_TYPES = ("form_qc", "content_qc", "cross_document_qc")


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _subject_type(value: Any) -> str:
    text = _clean(value)
    if text == "chart_document":
        return "document"
    return text or "document"


def _step(step: str, outcome: str, reason: str | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"step": step, "outcome": outcome, "reason": reason, "details": details or {}}


def _rule_code_from_finding(finding: dict[str, Any]) -> str | None:
    for key in ("rule_code", "rule_ref", "rule_id", "catalog_rule_code", "_checkpoint_id", "checkpoint_id"):
        value = _clean(finding.get(key))
        if value:
            return value
    for trigger in finding.get("trigger_conditions") or []:
        if not isinstance(trigger, dict):
            continue
        for key in ("checkpoint_id", "rule_code", "rule_id"):
            value = _clean(trigger.get(key))
            if value:
                return value
    return None


def _confidence_from_finding(finding: dict[str, Any]) -> float | None:
    for key in ("confidence", "confidence_score", "model_confidence"):
        if key not in finding:
            continue
        try:
            return float(finding.get(key))
        except (TypeError, ValueError):
            return None
    return None


def _quotes_from_finding(finding: dict[str, Any]) -> list[dict[str, Any]]:
    quotes: list[dict[str, Any]] = []
    for key in ("evidence_quotes", "evidence_spans", "evidence"):
        raw = finding.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    quotes.append(item)
                elif item:
                    quotes.append({"quote_text": str(item)})
    quote_text = finding.get("quote_text")
    if quote_text:
        quotes.append({"quote_text": str(quote_text)})
    return quotes


def _normalize_candidates(state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    candidates: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for idx, finding in enumerate(state.get("findings") or []):
        if not isinstance(finding, dict):
            continue
        rule_code = _rule_code_from_finding(finding)
        candidate_id = _clean(finding.get("candidate_id")) or _clean(finding.get("finding_id")) or f"finding-{idx}"
        if not rule_code:
            warnings.append(
                {
                    "kind": "unmapped_candidate_rule_code",
                    "reason": "missing_rule_code",
                    "candidate_id": candidate_id,
                    "count": 1,
                }
            )
            continue
        candidates.append(
            {
                "candidate_id": candidate_id,
                "rule_code": rule_code,
                "qc_type": _clean(finding.get("qc_type")),
                "subject_type": _subject_type(finding.get("subject_type")),
                "subject_ref": finding.get("subject_ref"),
                "chart_document_id": finding.get("chart_document_id"),
                "chart_section_id": finding.get("chart_section_id"),
                "source_file_id": finding.get("source_file_id"),
                "bundle_fingerprint": finding.get("bundle_fingerprint"),
                "candidate_title": finding.get("candidate_title") or finding.get("finding_title") or finding.get("title"),
                "candidate_detail": finding.get("candidate_detail") or finding.get("finding_detail") or finding.get("conclusion"),
                "reasoning_path": finding.get("reasoning_path"),
                "recommendation": finding.get("recommendation") or finding.get("recommended_action"),
                "confidence": _confidence_from_finding(finding),
                "checker_outcome": finding.get("checker_outcome"),
                "evidence_quotes": _quotes_from_finding(finding),
                "source_finding": finding,
            }
        )
    return candidates, warnings


def _section_ids(section_file: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    index = section_file.get("index")
    try:
        index_text = str(int(index))
    except (TypeError, ValueError):
        index_text = _clean(index)
    section_type = _clean(section_file.get("section_type"))
    if section_type and index_text:
        ids.append(f"{section_type}#{index_text}")
    if index_text:
        ids.append(index_text)
    explicit = _clean(section_file.get("section_id"))
    if explicit:
        ids.append(explicit)
    return ids


def _document_contexts(state: dict[str, Any]) -> list[dict[str, Any]]:
    verifier_context = state.get("qc_verifier_context") if isinstance(state.get("qc_verifier_context"), dict) else {}
    bundles = state.get("document_sections_bundle") if isinstance(state.get("document_sections_bundle"), dict) else {}
    docs: list[dict[str, Any]] = []
    for bundle in bundles.values():
        if not isinstance(bundle, dict):
            continue
        for section_file in bundle.get("section_files") or []:
            if not isinstance(section_file, dict):
                continue
            section_ids = _section_ids(section_file)
            chart_document_id = _clean(section_file.get("chart_document_id"))
            source_file_id = _clean(section_file.get("source_file_id"))
            if not chart_document_id:
                chart_document_id = _lookup_context(verifier_context, "chart_document_id_by_section_id", section_ids)
            if not source_file_id:
                source_file_id = _lookup_context(verifier_context, "source_file_id_by_section_id", section_ids)
            docs.append(
                {
                    "chart_document_id": chart_document_id or None,
                    "source_file_id": source_file_id or None,
                    "chart_section_id": section_ids[0] if section_ids else None,
                    "subject_ref": chart_document_id or (section_ids[0] if section_ids else None),
                    "text": str(section_file.get("text") or ""),
                    "page_number": section_file.get("page_number", section_file.get("start_page", section_file.get("page"))),
                }
            )
    return docs


def _lookup_context(context: dict[str, Any], key: str, section_ids: list[str]) -> str:
    mapping = context.get(key)
    if not isinstance(mapping, dict):
        return ""
    for section_id in section_ids:
        value = _clean(mapping.get(section_id))
        if value:
            return value
    return ""


def _find_document_text(
    documents: list[dict[str, Any]],
    *,
    chart_document_id: str | None,
    source_file_id: str | None,
    subject_ref: str | None,
) -> tuple[str, int | None]:
    for doc in documents:
        if chart_document_id and doc.get("chart_document_id") == chart_document_id:
            return str(doc.get("text") or ""), _page_int(doc.get("page_number"))
        if source_file_id and doc.get("source_file_id") == source_file_id:
            return str(doc.get("text") or ""), _page_int(doc.get("page_number"))
        if subject_ref and doc.get("subject_ref") == subject_ref:
            return str(doc.get("text") or ""), _page_int(doc.get("page_number"))
    return "", None


def _page_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _row_subject(shadow_row: dict[str, Any]) -> dict[str, Any]:
    subject_type = _subject_type(shadow_row.get("subject_type"))
    chart_document_id = shadow_row.get("chart_document_id")
    source_file_id = shadow_row.get("source_file_id")
    subject_ref = shadow_row.get("subject_ref") or chart_document_id or source_file_id
    return {
        "subject_type": subject_type,
        "subject_ref": subject_ref,
        "chart_document_id": chart_document_id,
        "chart_section_id": shadow_row.get("chart_section_id"),
        "source_file_id": source_file_id,
    }


def _matches_candidate(candidate: dict[str, Any], rule_code: str, subject: dict[str, Any]) -> bool:
    if candidate.get("rule_code") != rule_code:
        return False
    for key in ("chart_document_id", "source_file_id", "subject_ref", "bundle_fingerprint"):
        if candidate.get(key) and subject.get(key) and candidate.get(key) == subject.get(key):
            return True
    return not any(candidate.get(key) for key in ("chart_document_id", "source_file_id", "subject_ref", "bundle_fingerprint"))


def _find_candidate(candidates: list[dict[str, Any]], rule_code: str, subject: dict[str, Any]) -> dict[str, Any] | None:
    for candidate in candidates:
        if _matches_candidate(candidate, rule_code, subject):
            return candidate
    return None


def _evidence_policy(rule: dict[str, Any], mapping: dict[str, str | None]) -> str:
    explicit = _clean(rule.get("evidence_policy"))
    if explicit:
        return explicit
    if mapping.get("status") in {"pass", "na"}:
        return "optional"
    return "required"


def _rule_confidence_threshold(rule: dict[str, Any]) -> float:
    try:
        return float(rule.get("confidence_threshold"))
    except (TypeError, ValueError):
        return 0.6


def _candidate_text(candidate: dict[str, Any]) -> str:
    parts = [
        candidate.get("candidate_title"),
        candidate.get("candidate_detail"),
        candidate.get("reasoning_path"),
        candidate.get("recommendation"),
    ]
    for quote in candidate.get("evidence_quotes") or []:
        if isinstance(quote, dict):
            parts.append(quote.get("quote_text") or quote.get("quote") or quote.get("text"))
    return " ".join(str(part or "") for part in parts)


def _has_negative_signal(rule: dict[str, Any], candidate: dict[str, Any]) -> bool:
    haystack = normalize_quote_text(_candidate_text(candidate)).lower()
    for signal in rule.get("negative_signals") or []:
        needle = normalize_quote_text(str(signal or "")).lower()
        if needle and needle in haystack:
            return True
    return False


def _provenance(source_finding: dict[str, Any] | None, *, catalog_suppression: bool) -> dict[str, Any]:
    source = source_finding or {}
    payload = {
        "pre_suppress_finding_type": source.get("pre_suppress_finding_type"),
        "suppressed_original_reasoning_path": source.get("suppressed_original_reasoning_path"),
        "suppressed_original_conclusion": source.get("suppressed_original_conclusion"),
        "suppressed_original_recommendation": source.get("suppressed_original_recommendation"),
        "suppressed_by_rule_gate": False,
    }
    if "suppressed_by_rule_gate" in source:
        payload["suppressed_by_rule_gate"] = bool(source.get("suppressed_by_rule_gate"))
    elif any(payload[key] for key in (
        "pre_suppress_finding_type",
        "suppressed_original_reasoning_path",
        "suppressed_original_conclusion",
        "suppressed_original_recommendation",
    )):
        payload["suppressed_by_rule_gate"] = True
    elif catalog_suppression:
        payload["suppressed_by_rule_gate"] = False
    return payload


def _base_steps() -> list[dict[str, Any]]:
    return [
        _step("quote_exact_match", "skip"),
        _step("offset_page_resolver", "skip"),
        _step("rule_exists", "pass"),
        _step("applicability_gate", "pass"),
        _step("hard_gate", "skip"),
        _step("negative_signal", "skip"),
        _step("confidence_threshold", "skip"),
        _step("dedup_fingerprint", "pass"),
    ]


def _make_finding(
    *,
    review_run_id: str,
    rule: dict[str, Any],
    subject: dict[str, Any],
    mapping: dict[str, str | None],
    candidate: dict[str, Any] | None = None,
    bundle_fingerprint: str | None = None,
    evidence_anchors: list[dict[str, Any]] | None = None,
    step_results: list[dict[str, Any]] | None = None,
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    qc_type = _clean(rule.get("qc_type"))
    rule_code = _clean(rule.get("rule_code"))
    source_finding = candidate.get("source_finding") if candidate else None
    source_finding_id = _clean(source_finding.get("finding_id")) if isinstance(source_finding, dict) else None
    quotes = [str(anchor.get("quote_text") or "") for anchor in evidence_anchors or []]
    finding_fingerprint = compute_finding_fingerprint(
        qc_type=qc_type,
        rule_code=rule_code,
        subject_type=subject.get("subject_type"),
        subject_ref=subject.get("subject_ref"),
        bundle_fingerprint=bundle_fingerprint,
        evidence_quotes=quotes,
    )
    if source_finding_id:
        verifier_row_id = f"{review_run_id}::verifier::{finding_fingerprint}"
    else:
        verifier_row_id = compute_synth_qc_finding_id(
            review_run_id=review_run_id,
            qc_type=qc_type,
            rule_code=rule_code,
            subject_type=subject.get("subject_type"),
            subject_ref=subject.get("subject_ref"),
            bundle_fingerprint=bundle_fingerprint,
        )
    row = {
        "verifier_row_id": verifier_row_id,
        "source_candidate_id": candidate.get("candidate_id") if candidate else None,
        "source_finding_id": source_finding_id,
        "rule_code": rule_code,
        "rule_name": rule.get("rule_name"),
        "rule_summary": rule.get("rule_summary"),
        "severity": rule.get("severity"),
        "qc_type": qc_type,
        "subject_type": subject.get("subject_type"),
        "subject_ref": subject.get("subject_ref"),
        "chart_document_id": subject.get("chart_document_id"),
        "chart_section_id": subject.get("chart_section_id"),
        "source_file_id": subject.get("source_file_id"),
        "bundle_fingerprint": bundle_fingerprint,
        "status": mapping["status"],
        "verifier_status": mapping["verifier_status"],
        "suppressed_reason": mapping["suppressed_reason"],
        "finding_title": candidate.get("candidate_title") if candidate else rule.get("rule_name"),
        "finding_detail": candidate.get("candidate_detail") if candidate else rule.get("rule_summary"),
        "recommended_action": candidate.get("recommendation") if candidate else None,
        "confidence": candidate.get("confidence") if candidate else None,
        "evidence_anchors": evidence_anchors or [],
        "step_results": step_results or _base_steps(),
        "finding_fingerprint": finding_fingerprint,
        "created_at": None,
        "warnings": warnings or [],
    }
    row.update(_provenance(source_finding if isinstance(source_finding, dict) else None, catalog_suppression=mapping["verifier_status"] == "suppressed"))
    return row


def _subject_bundle_fingerprint(rule: dict[str, Any], subject: dict[str, Any]) -> str:
    return compute_bundle_fingerprint(
        qc_type=_clean(rule.get("qc_type")),
        rule_code=_clean(rule.get("rule_code")),
        subject_type=subject.get("subject_type"),
        subject_ref=subject.get("subject_ref"),
        chart_document_ids=[subject.get("chart_document_id")] if subject.get("chart_document_id") else [],
        chart_section_ids=[subject.get("chart_section_id")] if subject.get("chart_section_id") else [],
        source_file_ids=[subject.get("source_file_id")] if subject.get("source_file_id") else [],
    )


def _verify_candidate(
    *,
    rule: dict[str, Any],
    subject: dict[str, Any],
    candidate: dict[str, Any],
    documents: list[dict[str, Any]],
) -> tuple[str, str | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    text, page_number = _find_document_text(
        documents,
        chart_document_id=subject.get("chart_document_id"),
        source_file_id=subject.get("source_file_id"),
        subject_ref=subject.get("subject_ref"),
    )
    anchors, misses = match_quote_anchors(
        text,
        candidate.get("evidence_quotes") or [],
        source_file_id=subject.get("source_file_id"),
        chart_document_id=subject.get("chart_document_id"),
        chart_section_id=subject.get("chart_section_id"),
        page_number=page_number,
    )
    confidence = candidate.get("confidence")
    confidence_value = float(confidence) if confidence is not None else 0.0
    threshold = _rule_confidence_threshold(rule)
    negative = _has_negative_signal(rule, candidate)
    steps = _base_steps()
    steps[0] = _step("quote_exact_match", "fail" if misses else "pass", "quote_exact_match_failed" if misses else None)
    steps[1] = _step("offset_page_resolver", "fail" if (anchors and any(anchor.get("page_number") is None for anchor in anchors)) else "pass")
    steps[5] = _step("negative_signal", "fail" if negative else "pass", "negative_signal" if negative else None)
    steps[6] = _step("confidence_threshold", "pass" if confidence_value >= threshold else "fail", None, {"confidence": confidence_value, "threshold": threshold})
    warnings = [{"kind": "quote_exact_match_failed", "quote_text": miss.get("quote_text")} for miss in misses]
    if confidence_value < 0.4:
        return "suppressed", "low_confidence", anchors, steps, warnings
    if negative:
        return "needs_review", None, anchors, steps, warnings
    if misses:
        return "needs_review", None, anchors, steps, warnings
    if confidence_value < threshold:
        return "needs_review", None, anchors, steps, warnings
    return "confirmed", None, anchors, steps, warnings


def _formal_row(
    *,
    review_run_id: str,
    rule: dict[str, Any],
    shadow_row: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    subject = _row_subject(shadow_row)
    bundle_fp = _subject_bundle_fingerprint(rule, subject)
    rule_code = _clean(rule.get("rule_code"))
    subtype = _clean(shadow_row.get("shadow_subtype")) or "unknown_report"
    steps = _base_steps()
    steps[3] = _step("applicability_gate", "pass" if shadow_row.get("shadow_verdict") == "applicable" else "fail", shadow_row.get("notes"))
    if rule_code == "ER-34":
        gate = evaluate_er34_with_subtype({"rule_code": "ER-34", "finding_id": f"verifier::{subject.get('subject_ref') or ''}"}, subtype, enabled=True, context=None)
        if gate.action == actions.SUPPRESS:
            steps[4] = _step("hard_gate", "fail", gate.suppressed_reason)
            mapping = map_formal_checker_outcome("hard_gate_fail", suppressed_reason=gate.suppressed_reason)
            return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp, step_results=steps)
        steps[4] = _step("hard_gate", "pass", gate.cause)

    verdict = _clean(shadow_row.get("shadow_verdict"))
    if verdict in {"suppressed", "hard_gate_fail"}:
        reason = shadow_row.get("suppressed_reason") or rule.get("na_suppressed_reason") or "hard_gate_failed"
        mapping = map_formal_checker_outcome("na", na_is_suppressed=True, na_suppressed_reason=str(reason))
        return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp, step_results=steps)
    if verdict == "na":
        mapping = map_formal_checker_outcome(
            "na",
            na_is_suppressed=bool(rule.get("na_is_suppressed")),
            na_suppressed_reason=rule.get("na_suppressed_reason"),
        )
        return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp, step_results=steps)
    if verdict == "blocked":
        mapping = map_formal_checker_outcome("blocked", suppressed_reason=shadow_row.get("suppressed_reason") or "shadow_blocked")
        return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp, step_results=steps)

    candidate = _find_candidate(candidates, rule_code, subject)
    checker_outcome = _clean(candidate.get("checker_outcome")) if candidate else ""
    if checker_outcome:
        mapping = map_formal_checker_outcome(
            checker_outcome,
            na_is_suppressed=bool(rule.get("na_is_suppressed")),
            na_suppressed_reason=rule.get("na_suppressed_reason"),
            suppressed_reason=candidate.get("suppressed_reason") or "checker_blocked",
        )
        return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, candidate=candidate, bundle_fingerprint=bundle_fp, step_results=steps)

    mapping = map_formal_checker_outcome("blocked", suppressed_reason="checker_result_missing")
    return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp, step_results=steps)


def _content_row(
    *,
    review_run_id: str,
    rule: dict[str, Any],
    shadow_row: dict[str, Any],
    candidates: list[dict[str, Any]],
    documents: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if shadow_row.get("shadow_verdict") != "applicable":
        return None
    subject = _row_subject(shadow_row)
    bundle_fp = _subject_bundle_fingerprint(rule, subject)
    candidate = _find_candidate(candidates, _clean(rule.get("rule_code")), subject)
    if not candidate:
        mapping = map_content_verifier_outcome("no_candidate")
        return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp)
    outcome, reason, anchors, steps, warnings = _verify_candidate(rule=rule, subject=subject, candidate=candidate, documents=documents)
    mapping = map_content_verifier_outcome(outcome, suppressed_reason=reason)
    policy = _evidence_policy(rule, mapping)
    if policy == "optional" and outcome == "needs_review" and any(w.get("kind") == "quote_exact_match_failed" for w in warnings):
        mapping = map_content_verifier_outcome("confirmed")
        steps[0] = _step("quote_exact_match", "fail", "optional_quote_missing")
    return _make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, candidate=candidate, bundle_fingerprint=bundle_fp, evidence_anchors=anchors, step_results=steps, warnings=warnings)


def _cross_rows(
    *,
    review_run_id: str,
    rule: dict[str, Any],
    shadow_rows: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    documents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    required = [_clean(item) for item in rule.get("required_documents") or [] if _clean(item)]
    available = {_clean(row.get("shadow_subtype")) for row in shadow_rows if _clean(row.get("shadow_subtype"))}
    missing = [item for item in required if item not in available]
    chart_document_ids = [str(row.get("chart_document_id")) for row in shadow_rows if row.get("chart_document_id")]
    source_file_ids = [str(row.get("source_file_id")) for row in shadow_rows if row.get("source_file_id")]
    bundle_fp = compute_bundle_fingerprint(
        qc_type=_clean(rule.get("qc_type")),
        rule_code=_clean(rule.get("rule_code")),
        subject_type="bundle",
        subject_ref=None,
        chart_document_ids=chart_document_ids,
        source_file_ids=source_file_ids,
    )
    subject = {
        "subject_type": "bundle",
        "subject_ref": f"bundle:{bundle_fp}",
        "chart_document_id": None,
        "chart_section_id": None,
        "source_file_id": None,
        "bundle_fingerprint": bundle_fp,
    }
    rows: list[dict[str, Any]] = []
    for missing_type in missing:
        mapping = map_cross_verifier_outcome("missing_required_doc", suppressed_reason=f"missing_required_doc:{missing_type}")
        rows.append(_make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp))
    if rows:
        return rows
    candidate = _find_candidate(candidates, _clean(rule.get("rule_code")), subject)
    if not candidate:
        mapping = map_cross_verifier_outcome("no_candidate")
        return [_make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, bundle_fingerprint=bundle_fp)]
    outcome, reason, anchors, steps, warnings = _verify_candidate(rule=rule, subject=subject, candidate=candidate, documents=documents)
    mapping = map_cross_verifier_outcome(outcome, suppressed_reason=reason)
    return [_make_finding(review_run_id=review_run_id, rule=rule, subject=subject, mapping=mapping, candidate=candidate, bundle_fingerprint=bundle_fp, evidence_anchors=anchors, step_results=steps, warnings=warnings)]


def _summary(rows: list[dict[str, Any]], *, deduped_count: int) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "total_rows": len(rows),
        "form_qc": {"pass": 0, "fail": 0, "na": 0, "blocked": 0, "confirmed": 0, "suppressed": 0},
        "content_qc": {"pass": 0, "fail": 0, "na": 0, "blocked": 0, "confirmed": 0, "needs_review": 0, "suppressed": 0},
        "cross_document_qc": {"pass": 0, "fail": 0, "na": 0, "blocked": 0, "confirmed": 0, "needs_review": 0, "suppressed": 0},
        "deduped_count": deduped_count,
        "quote_mismatch_count": 0,
        "missing_required_doc_count": 0,
    }
    for row in rows:
        bucket = summary.get(row.get("qc_type"))
        if not isinstance(bucket, dict):
            continue
        status = row.get("status")
        verifier_status = row.get("verifier_status")
        if status in bucket:
            bucket[status] += 1
        if verifier_status in bucket:
            bucket[verifier_status] += 1
        summary["quote_mismatch_count"] += sum(1 for warning in row.get("warnings") or [] if warning.get("kind") == "quote_exact_match_failed")
        if str(row.get("suppressed_reason") or "").startswith("missing_required_doc:"):
            summary["missing_required_doc_count"] += 1
    return summary


def evaluate_catalog_verifier(
    state: dict[str, Any],
    catalog: dict[str, Any],
    shadow_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    review_run_id = _clean(state.get("run_id"))
    current_capability = _current_capability_type(state)
    active_rules = [
        rule
        for rule in catalog.get("active_rules") or []
        if isinstance(rule, dict)
        and (not current_capability or _rule_capability_type(rule) == current_capability)
    ]
    active_rule_codes = {_clean(rule.get("rule_code")) for rule in active_rules}
    candidates, candidate_warnings = _normalize_candidates(state)
    documents = _document_contexts(state)
    rows_by_rule: dict[str, list[dict[str, Any]]] = {}
    for row in shadow_findings:
        if isinstance(row, dict):
            rows_by_rule.setdefault(_clean(row.get("rule_code")), []).append(row)

    rows: list[dict[str, Any]] = []
    deduped_count = 0
    used_candidate_ids: set[str] = set()
    seen_fingerprints: set[str] = set()
    for rule in active_rules:
        qc_type = _clean(rule.get("qc_type"))
        rule_rows = rows_by_rule.get(_clean(rule.get("rule_code")), [])
        produced: list[dict[str, Any]] = []
        if qc_type == "form_qc":
            produced = [_formal_row(review_run_id=review_run_id, rule=rule, shadow_row=row, candidates=candidates) for row in rule_rows]
        elif qc_type == "content_qc":
            produced = [
                row
                for row in (
                    _content_row(review_run_id=review_run_id, rule=rule, shadow_row=shadow_row, candidates=candidates, documents=documents)
                    for shadow_row in rule_rows
                )
                if row is not None
            ]
        elif qc_type == "cross_document_qc":
            produced = _cross_rows(review_run_id=review_run_id, rule=rule, shadow_rows=rule_rows, candidates=candidates, documents=documents)
        for row in produced:
            source_candidate_id = _clean(row.get("source_candidate_id"))
            if source_candidate_id:
                used_candidate_ids.add(source_candidate_id)
            fingerprint = row.get("finding_fingerprint")
            if fingerprint in seen_fingerprints:
                deduped_count += 1
                continue
            seen_fingerprints.add(fingerprint)
            rows.append(row)

    unmapped_counts: dict[str, int] = {}
    for candidate in candidates:
        rule_code = _clean(candidate.get("rule_code"))
        candidate_id = _clean(candidate.get("candidate_id"))
        if rule_code in active_rule_codes and candidate_id in used_candidate_ids:
            continue
        reason = "catalog_rule_not_found" if rule_code not in active_rule_codes else "candidate_subject_not_matched"
        key = f"{reason}:{rule_code or '<missing>'}"
        unmapped_counts[key] = unmapped_counts.get(key, 0) + 1
    for key, count in sorted(unmapped_counts.items()):
        reason, rule_code = key.split(":", 1)
        candidate_warnings.append(
            {
                "kind": "unmapped_candidate_rule_code",
                "reason": reason,
                "rule_code": rule_code,
                "count": count,
            }
        )

    return {
        "verifier_version": VERIFIER_VERSION,
        "verifier_findings": rows,
        "verifier_summary": _summary(rows, deduped_count=deduped_count),
        "warnings": candidate_warnings,
    }


def verifier_failure_warning(exc: Exception) -> dict[str, str]:
    return {
        "kind": "catalog_verifier_failure",
        "message": str(exc),
        "exception_type": type(exc).__name__,
        "traceback": traceback.format_exc(),
    }


def _current_capability_type(state: dict[str, Any]) -> str:
    current = _clean(state.get("current_capability_type"))
    if current:
        return current
    csr = state.get("current_case_skill_run")
    if isinstance(csr, dict):
        current = _clean(csr.get("capability_type"))
        if current:
            return current
    selected = state.get("selected_skills")
    if isinstance(selected, list) and len(selected) == 1 and isinstance(selected[0], dict):
        return _clean(selected[0].get("capability_type"))
    return ""


def _rule_capability_type(rule: dict[str, Any]) -> str:
    capability = _clean(rule.get("capability_type"))
    if capability:
        return capability
    # Existing chart-QC catalog rules predate capability_type. Treat them as
    # chart_qc so future pharma rules do not accidentally evaluate ER-* rules.
    if _clean(rule.get("qc_type")):
        return "chart_qc"
    return ""
