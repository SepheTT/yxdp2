from __future__ import annotations

import json
from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json
from app.graph.state import GraphState
from app.qc_report.models import COMPILER_VERSION, ReportInputs, ReportPayload
from app.qc_verifier.fingerprint import compute_synth_qc_finding_id


class MissingReportInputsError(RuntimeError):
    """Raised when compile_report_from_state is called before the builder."""


def _assemble_report(inputs: ReportInputs) -> ReportPayload:
    review_run_id = _clean(inputs.get("review_run_id"))
    if not review_run_id:
        raise ValueError("ReportInputs.review_run_id is required")
    qc_run_id = _clean(inputs.get("qc_run_id"))
    if not qc_run_id:
        raise ValueError("ReportInputs.qc_run_id is required")

    verifier_rows = sorted(
        [row for row in inputs.get("findings") or [] if isinstance(row, dict)],
        key=_row_sort_key,
    )
    findings_subject = inputs.get("findings_subject") or {}
    qc_findings: list[dict[str, Any]] = []
    qc_evidence: list[dict[str, Any]] = []
    qc_targets: list[dict[str, Any]] = []

    for row in verifier_rows:
        qc_finding_id = _qc_finding_id(review_run_id, row)
        subject = findings_subject.get(qc_finding_id) if isinstance(findings_subject, dict) else None
        qc_findings.append(_qc_finding_row(qc_finding_id, qc_run_id, review_run_id, row))
        qc_evidence.extend(_qc_evidence_rows(qc_finding_id, row.get("evidence_anchors") or []))
        qc_targets.extend(_qc_target_rows(qc_finding_id, (subject or {}).get("targets") or []))

    return {
        "compiler_version": inputs.get("compiler_version") or COMPILER_VERSION,
        "catalog_hash": inputs.get("catalog_hash"),
        "review_run_id": review_run_id,
        "case_id": inputs.get("case_id"),
        "review_types": list(inputs.get("review_types") or []),
        "qc_run_id": qc_run_id,
        "qc_findings": qc_findings,
        "qc_evidence": qc_evidence,
        "qc_finding_targets": qc_targets,
        "findings_subject": dict(inputs.get("findings_subject") or {}),
        "evidence_anchors": dict(inputs.get("evidence_anchors") or {}),
        "findings_index": dict(inputs.get("findings_index") or {}),
        "coverage": dict(inputs.get("coverage") or {}),
        "unknown_documents": list(inputs.get("unknown_documents") or []),
        "summary": _summary(qc_findings),
        "warnings": list(inputs.get("warnings") or []),
    }


def compile_report_from_state(state: GraphState) -> ReportPayload:
    inputs = state.get("report_inputs")
    if not inputs:
        raise MissingReportInputsError("state['report_inputs'] missing before compile_report_from_state")
    return _assemble_report(inputs)  # type: ignore[arg-type]


def compile_report_from_run(qc_run_id: str, conn) -> ReportPayload:
    run = fetch_one(conn, "SELECT * FROM qc_run WHERE qc_run_id = %s", (qc_run_id,))
    if not run:
        raise ValueError(f"qc_run not found: {qc_run_id}")
    review_run_id = _clean(run.get("review_run_id"))
    review_run = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (review_run_id,)) or {}

    findings = fetch_all(
        conn,
        """
        SELECT * FROM qc_finding
        WHERE qc_run_id = %s
        ORDER BY qc_type, rule_code, subject_type, subject_ref, qc_finding_id
        """,
        (qc_run_id,),
    )
    evidence_rows = fetch_all(
        conn,
        """
        SELECT * FROM qc_evidence
        WHERE qc_finding_id IN (
          SELECT qc_finding_id FROM qc_finding WHERE qc_run_id = %s
        )
        ORDER BY qc_finding_id, qc_evidence_id
        """,
        (qc_run_id,),
    )
    target_rows = fetch_all(
        conn,
        """
        SELECT * FROM qc_finding_targets
        WHERE qc_finding_id IN (
          SELECT qc_finding_id FROM qc_finding WHERE qc_run_id = %s
        )
        ORDER BY qc_finding_id, qc_finding_target_id
        """,
        (qc_run_id,),
    )
    chart_assets = _chart_assets_from_run(conn, findings, evidence_rows, target_rows)
    verifier_rows = _verifier_rows_from_persisted(review_run_id, findings, evidence_rows)
    findings_subject = _findings_subject_from_persisted(findings, target_rows)
    evidence_anchors = _evidence_anchors_from_persisted(evidence_rows)
    findings_index = _findings_index_from_persisted(findings)
    inputs: ReportInputs = {
        "review_run_id": review_run_id,
        "qc_run_id": _clean(run.get("qc_run_id")),
        "catalog_hash": _clean(run.get("rulebase_version")) or None,
        "case_id": review_run.get("case_id"),
        "review_types": loads_json(review_run.get("review_types_json"), []),
        "findings": verifier_rows,
        "aggregated_findings": loads_json(review_run.get("aggregated_findings_json"), []),
        "missing_facts_raw": loads_json(review_run.get("missing_facts_raw_json"), {}),
        "chart_assets": chart_assets,
        "findings_subject": findings_subject,
        "evidence_anchors": evidence_anchors,
        "findings_index": findings_index,
        "coverage": _coverage_from_persisted(findings),
        "unknown_documents": _unknown_documents_from_assets(chart_assets),
        "catalog_shadow": None,
        "compiler_version": COMPILER_VERSION,
        "warnings": [],
    }
    return _assemble_report(inputs)


def _qc_finding_row(qc_finding_id: str, qc_run_id: str, review_run_id: str, row: dict[str, Any]) -> dict[str, Any]:
    suppressed = row.get("verifier_status") == "suppressed"
    return {
        "qc_finding_id": qc_finding_id,
        "qc_run_id": qc_run_id,
        "review_run_id": review_run_id,
        "qc_type": row.get("qc_type"),
        "rule_id": row.get("rule_id"),
        "rule_code": row.get("rule_code"),
        "rule_name": row.get("rule_name"),
        "rule_summary": row.get("rule_summary"),
        "subject_type": row.get("subject_type") or "document",
        "subject_ref": row.get("subject_ref"),
        "chart_document_id": row.get("chart_document_id"),
        "chart_section_id": row.get("chart_section_id"),
        "source_file_id": row.get("source_file_id"),
        "bundle_fingerprint": row.get("bundle_fingerprint"),
        "severity": row.get("severity"),
        "status": row.get("status"),
        "verifier_status": row.get("verifier_status"),
        "suppressed_reason": row.get("suppressed_reason"),
        "finding_title": row.get("finding_title"),
        "finding_detail": row.get("finding_detail"),
        "recommended_action": row.get("recommended_action"),
        "confidence": row.get("confidence"),
        "pre_suppress_finding_type": row.get("pre_suppress_finding_type") if suppressed else None,
        "suppressed_original_reasoning_path": row.get("suppressed_original_reasoning_path") if suppressed else None,
        "suppressed_original_conclusion": row.get("suppressed_original_conclusion") if suppressed else None,
        "suppressed_original_recommendation": row.get("suppressed_original_recommendation") if suppressed else None,
        "suppressed_by_rule_gate": bool(row.get("suppressed_by_rule_gate")) if suppressed else False,
        "finding_payload": dict(row),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _qc_evidence_rows(qc_finding_id: str, anchors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, anchor in enumerate([item for item in anchors if isinstance(item, dict)], start=1):
        parse_run_id = _qc_evidence_parse_run(anchor)
        rows.append(
            {
                "qc_evidence_id": f"{qc_finding_id}::qcev::{idx}",
                "qc_finding_id": qc_finding_id,
                "source_file_id": anchor.get("source_file_id"),
                "chart_document_id": anchor.get("chart_document_id"),
                "chart_section_id": anchor.get("chart_section_id"),
                "source_kind": anchor.get("source_kind"),
                "source_id": anchor.get("source_id"),
                "source_chunk_id": anchor.get("source_chunk_id"),
                "source_parse_run_id": parse_run_id,
                "page_number": anchor.get("page_number"),
                "quote_text": anchor.get("quote_text"),
                "evidence_payload": _qc_evidence_payload(anchor),
                "created_at": anchor.get("created_at"),
            }
        )
    return rows


def _qc_evidence_parse_run(evidence: dict[str, Any]) -> str | None:
    """D11: pin the parse version behind a qc_evidence row (None for non-KB)."""
    from app.services.evidence_version_anchor import anchored_values

    if not isinstance(evidence, dict):
        return None
    parse_run_id, _ = anchored_values(evidence)
    return parse_run_id


def _qc_evidence_payload(evidence: dict[str, Any], source: dict[str, Any] | None = None) -> dict[str, Any]:
    """Mirror the version anchor into evidence_payload so previews stay exact."""
    from app.services.evidence_version_anchor import version_provenance

    if not isinstance(evidence, dict):
        return evidence
    anchor = version_provenance(source if isinstance(source, dict) else evidence)
    return {**evidence, **anchor} if anchor else dict(evidence)


def _qc_target_rows(qc_finding_id: str, targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, target in enumerate([item for item in targets if isinstance(item, dict)], start=1):
        if not any(target.get(key) for key in ("chart_document_id", "chart_section_id", "source_file_id")):
            continue
        rows.append(
            {
                "qc_finding_target_id": f"{qc_finding_id}::target::{idx}",
                "qc_finding_id": qc_finding_id,
                "chart_document_id": target.get("chart_document_id"),
                "chart_section_id": target.get("chart_section_id"),
                "source_file_id": target.get("source_file_id"),
                "target_role": target.get("target_role") or target.get("role") or "primary",
                "target_payload": dict(target),
                "created_at": target.get("created_at"),
            }
        )
    return rows


def _verifier_rows_from_persisted(
    review_run_id: str,
    findings: list[dict[str, Any]],
    evidence_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    evidence_by_finding: dict[str, list[dict[str, Any]]] = {}
    for evidence in evidence_rows:
        evidence_by_finding.setdefault(str(evidence.get("qc_finding_id") or ""), []).append(_anchor_from_evidence(evidence))
    rows: list[dict[str, Any]] = []
    for finding in findings:
        row = dict(_json_payload(finding.get("finding_payload"), {}))
        row.update(
            {
                "source_finding_id": _source_finding_id(review_run_id, finding.get("qc_finding_id")),
                "rule_code": finding.get("rule_code"),
                "rule_name": finding.get("rule_name"),
                "rule_summary": finding.get("rule_summary"),
                "severity": finding.get("severity"),
                "qc_type": finding.get("qc_type"),
                "subject_type": finding.get("subject_type"),
                "subject_ref": finding.get("subject_ref"),
                "chart_document_id": finding.get("chart_document_id"),
                "chart_section_id": finding.get("chart_section_id"),
                "source_file_id": finding.get("source_file_id"),
                "bundle_fingerprint": finding.get("bundle_fingerprint"),
                "status": finding.get("status"),
                "verifier_status": finding.get("verifier_status"),
                "suppressed_reason": finding.get("suppressed_reason"),
                "finding_title": finding.get("finding_title"),
                "finding_detail": finding.get("finding_detail"),
                "recommended_action": finding.get("recommended_action"),
                "confidence": finding.get("confidence"),
                "pre_suppress_finding_type": finding.get("pre_suppress_finding_type"),
                "suppressed_original_reasoning_path": finding.get("suppressed_original_reasoning_path"),
                "suppressed_original_conclusion": finding.get("suppressed_original_conclusion"),
                "suppressed_original_recommendation": finding.get("suppressed_original_recommendation"),
                "suppressed_by_rule_gate": bool(finding.get("suppressed_by_rule_gate")),
                "evidence_anchors": evidence_by_finding.get(str(finding.get("qc_finding_id") or ""), []),
            }
        )
        rows.append(row)
    return rows


def _chart_assets_from_run(
    conn,
    findings: list[dict[str, Any]],
    evidence_rows: list[dict[str, Any]],
    target_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    source_file_ids = _stable_ids(
        [row.get("source_file_id") for row in findings + evidence_rows + target_rows]
    )
    chart_document_ids = _stable_ids(
        [row.get("chart_document_id") for row in findings + evidence_rows + target_rows]
    )
    source_files = fetch_all(conn, "SELECT * FROM source_file WHERE source_file_id = ANY(%s) ORDER BY source_file_id", (source_file_ids,)) if source_file_ids else []
    chart_documents = fetch_all(conn, "SELECT * FROM chart_document WHERE chart_document_id = ANY(%s) ORDER BY chart_document_id", (chart_document_ids,)) if chart_document_ids else []
    audit_rows = fetch_all(conn, "SELECT * FROM document_subtype_audit WHERE chart_document_id = ANY(%s) ORDER BY chart_document_id", (chart_document_ids,)) if chart_document_ids else []
    return {
        "source_files": source_files,
        "chart_documents": chart_documents,
        "subtype_audit_by_chart_document_id": {
            str(row.get("chart_document_id")): {
                "rule_based_subtype": row.get("rule_based_subtype"),
                "llm_subtype": row.get("llm_subtype"),
                "final_subtype": row.get("final_subtype"),
                "decision_source": row.get("decision_source"),
                "audit_payload": _json_payload(row.get("audit_payload"), {}),
            }
            for row in audit_rows
        },
        "context": {},
    }


def _findings_subject_from_persisted(
    findings: list[dict[str, Any]],
    target_rows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    targets_by_finding: dict[str, list[dict[str, Any]]] = {}
    for target in target_rows:
        targets_by_finding.setdefault(str(target.get("qc_finding_id") or ""), []).append(
            {
                "chart_document_id": target.get("chart_document_id"),
                "chart_section_id": target.get("chart_section_id"),
                "source_file_id": target.get("source_file_id"),
                "target_role": target.get("target_role"),
            }
        )
    return {
        str(row.get("qc_finding_id")): {
            "subject_type": row.get("subject_type"),
            "subject_ref": row.get("subject_ref"),
            "chart_document_id": row.get("chart_document_id"),
            "chart_section_id": row.get("chart_section_id"),
            "source_file_id": row.get("source_file_id"),
            "bundle_fingerprint": row.get("bundle_fingerprint"),
            "targets": targets_by_finding.get(str(row.get("qc_finding_id") or ""), []),
        }
        for row in findings
    }


def _evidence_anchors_from_persisted(evidence_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("qc_evidence_id")): {
            "finding_id": row.get("qc_finding_id"),
            **_anchor_from_evidence(row),
        }
        for row in evidence_rows
    }


def _findings_index_from_persisted(findings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("qc_finding_id")): {
            "qc_type": row.get("qc_type"),
            "rule_code": row.get("rule_code"),
            "rule_name": row.get("rule_name"),
            "rule_summary": row.get("rule_summary"),
            "severity": row.get("severity"),
            "status": row.get("status"),
            "verifier_status": row.get("verifier_status"),
            "suppressed_reason": row.get("suppressed_reason"),
            "finding_title": row.get("finding_title"),
            "finding_detail": row.get("finding_detail"),
            "recommended_action": row.get("recommended_action"),
            "confidence": row.get("confidence"),
            "created_at": row.get("created_at"),
        }
        for row in findings
    }


def _coverage_from_persisted(findings: list[dict[str, Any]]) -> dict[str, Any]:
    formal = {"total_pairs": 0, "pass": 0, "fail": 0, "na": 0, "blocked": 0}
    content = {"total_pairs": 0, "confirmed": 0, "needs_review": 0, "suppressed": 0, "pass": 0}
    cross = {"total_pairs": 0, "confirmed": 0, "needs_review": 0, "suppressed": 0, "pass": 0, "missing_required_docs": []}
    for row in findings:
        qc_type = row.get("qc_type")
        status = row.get("status")
        verifier_status = row.get("verifier_status")
        if qc_type == "form_qc":
            formal["total_pairs"] += 1
            if status in {"pass", "fail", "na", "blocked"}:
                formal[status] += 1
        elif qc_type == "content_qc":
            content["total_pairs"] += 1
            if verifier_status in {"confirmed", "needs_review", "suppressed"}:
                content[verifier_status] += 1
            if status == "pass":
                content["pass"] += 1
        elif qc_type == "cross_document_qc":
            cross["total_pairs"] += 1
            if verifier_status in {"confirmed", "needs_review", "suppressed"}:
                cross[verifier_status] += 1
            if status == "pass":
                cross["pass"] += 1
            reason = str(row.get("suppressed_reason") or "")
            if reason.startswith("missing_required_doc:"):
                cross["missing_required_docs"].append({"rule_code": row.get("rule_code"), "reason": reason})
    return {
        "formal": formal,
        "content": content,
        "cross": cross,
        "rule_families_checked": sorted({_clean(row.get("rule_code")) for row in findings if _clean(row.get("rule_code"))}),
        "docs_covered": sorted({_clean(row.get("chart_document_id")) for row in findings if _clean(row.get("chart_document_id"))}),
        "bundles_covered": sorted({_clean(row.get("bundle_fingerprint")) for row in findings if _clean(row.get("bundle_fingerprint"))}),
    }


def _unknown_documents_from_assets(chart_assets: dict[str, Any]) -> list[dict[str, Any]]:
    audit = chart_assets.get("subtype_audit_by_chart_document_id") or {}
    rows: list[dict[str, Any]] = []
    for doc in chart_assets.get("chart_documents") or []:
        doc_id = str(doc.get("chart_document_id") or "")
        subtype_audit = audit.get(doc_id) if isinstance(audit, dict) else {}
        if (subtype_audit or {}).get("final_subtype") != "unknown_report":
            continue
        payload = (subtype_audit or {}).get("audit_payload") or {}
        rows.append(
            {
                "chart_document_id": doc_id,
                "source_file_id": doc.get("source_file_id"),
                "normalized_title": doc.get("normalized_title"),
                "reason": payload.get("unknown_reason") if isinstance(payload, dict) else "unknown_report",
            }
        )
    return rows


def _summary(qc_findings: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, Any] = {
        "total_findings": len(qc_findings),
        "by_status": {"pass": 0, "fail": 0, "na": 0, "blocked": 0},
        "by_verifier_status": {"confirmed": 0, "needs_review": 0, "suppressed": 0},
    }
    for row in qc_findings:
        if row.get("status") in counts["by_status"]:
            counts["by_status"][row["status"]] += 1
        if row.get("verifier_status") in counts["by_verifier_status"]:
            counts["by_verifier_status"][row["verifier_status"]] += 1
    return counts


def _anchor_from_evidence(row: dict[str, Any]) -> dict[str, Any]:
    # `source_parse_run_id` round-trips so recompiling a persisted run cannot
    # silently drop the version anchor and re-write the evidence unversioned.
    return {
        "source_file_id": row.get("source_file_id"),
        "chart_document_id": row.get("chart_document_id"),
        "chart_section_id": row.get("chart_section_id"),
        "source_kind": row.get("source_kind"),
        "source_id": row.get("source_id"),
        "source_chunk_id": row.get("source_chunk_id"),
        "source_parse_run_id": row.get("source_parse_run_id"),
        "page_number": row.get("page_number"),
        "quote_text": row.get("quote_text"),
    }


def _source_finding_id(review_run_id: str, qc_finding_id: Any) -> str | None:
    text = _clean(qc_finding_id)
    synth_prefix = f"{review_run_id}::synth::"
    legacy_prefix = f"{review_run_id}::"
    if text.startswith(synth_prefix):
        return None
    if text.startswith(legacy_prefix):
        return text[len(legacy_prefix):]
    return None


def _qc_finding_id(review_run_id: str, row: dict[str, Any]) -> str:
    source_finding_id = _clean(row.get("source_finding_id"))
    if source_finding_id:
        return f"{review_run_id}::{source_finding_id}"
    return compute_synth_qc_finding_id(
        review_run_id=review_run_id,
        qc_type=_clean(row.get("qc_type")),
        rule_code=_clean(row.get("rule_code")),
        subject_type=row.get("subject_type"),
        subject_ref=row.get("subject_ref"),
        bundle_fingerprint=row.get("bundle_fingerprint"),
    )


def _row_sort_key(row: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        _clean(row.get("qc_type")),
        _clean(row.get("rule_code")),
        _clean(row.get("subject_type")),
        _clean(row.get("subject_ref")),
        _clean(row.get("source_candidate_id")),
    )


def _stable_ids(values: list[Any]) -> list[str]:
    return sorted({_clean(value) for value in values if _clean(value)})


def _json_payload(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return default


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()
