from __future__ import annotations

import copy
from typing import Any

from app.graph.state import GraphState
from app.qc_report.models import COMPILER_VERSION, ReportInputs
from app.qc_rules.loader import CatalogBundle, RuleEntry, load_active_catalog
from app.qc_verifier.catalog_verifier import evaluate_catalog_verifier
from app.qc_verifier.fingerprint import compute_synth_qc_finding_id


class MissingChartAssetsError(RuntimeError):
    """Raised when the Phase D shadow compiler lacks chart assets."""


class UnsupportedScopeError(RuntimeError):
    """Raised when a catalog scope cannot be materialized safely."""


def is_chart_qc_state(state: GraphState | dict[str, Any]) -> bool:
    meta_bundle = state.get("skill_meta_bundle") or {}
    review_types = [str(item or "") for item in state.get("review_types") or []]
    for review_type in review_types:
        meta = meta_bundle.get(review_type) if isinstance(meta_bundle, dict) else None
        if isinstance(meta, dict) and meta.get("capability_type") == "chart_qc":
            return True
        if "chart_qc" in review_type:
            return True
    if isinstance(meta_bundle, dict):
        return any(isinstance(meta, dict) and meta.get("capability_type") == "chart_qc" for meta in meta_bundle.values())
    return False


def build_report_inputs_from_state(
    state: GraphState | dict[str, Any],
    *,
    catalog: CatalogBundle | None = None,
) -> ReportInputs:
    chart_assets = state.get("chart_assets")
    if not isinstance(chart_assets, dict):
        raise MissingChartAssetsError("chart_assets missing before build_report_inputs")

    catalog = catalog or load_active_catalog(include_inactive=False)
    applicability_rows = build_compiler_applicability_rows(state, catalog)
    verifier_payload = evaluate_catalog_verifier(dict(state), catalog, applicability_rows)
    verifier_findings = list(verifier_payload.get("verifier_findings") or [])
    review_run_id = _clean(state.get("run_id"))
    qc_run_id = f"{review_run_id}::qc"

    findings_subject = _build_findings_subject(review_run_id, verifier_findings, chart_assets)
    evidence_anchors = _build_evidence_anchors(review_run_id, verifier_findings)
    findings_index = _build_findings_index(review_run_id, verifier_findings)
    coverage = _build_coverage(verifier_findings)
    unknown_documents = _unknown_documents(chart_assets)

    return {
        "review_run_id": review_run_id,
        "qc_run_id": qc_run_id,
        "catalog_hash": _clean(catalog.get("catalog_hash")) or None,
        "case_id": state.get("case_id"),
        "review_types": [str(item) for item in state.get("review_types") or []],
        "findings": verifier_findings,
        "aggregated_findings": list(state.get("aggregated_findings") or []),
        "missing_facts_raw": dict(state.get("missing_facts_raw") or {}),
        "chart_assets": copy.deepcopy(chart_assets),
        "findings_subject": findings_subject,
        "evidence_anchors": evidence_anchors,
        "findings_index": findings_index,
        "coverage": coverage,
        "unknown_documents": unknown_documents,
        "catalog_shadow": copy.deepcopy(state.get("catalog_shadow")) if isinstance(state.get("catalog_shadow"), dict) else None,
        "compiler_version": COMPILER_VERSION,
        "warnings": list(verifier_payload.get("warnings") or []),
    }


def build_compiler_applicability_rows(
    state: GraphState | dict[str, Any],
    catalog: CatalogBundle,
) -> list[dict[str, Any]]:
    chart_assets = state.get("chart_assets") if isinstance(state.get("chart_assets"), dict) else {}
    documents = [doc for doc in chart_assets.get("chart_documents") or [] if isinstance(doc, dict)]
    subtype_audit = chart_assets.get("subtype_audit_by_chart_document_id") or {}
    review_run_id = _clean(state.get("run_id"))
    rows: list[dict[str, Any]] = []

    for rule in catalog.get("active_rules") or []:
        if not isinstance(rule, dict):
            continue
        qc_type = _clean(rule.get("qc_type"))
        scope = _scope(rule)
        if scope == "unscoped":
            rows.append(_row(rule, subject_type="case", subject_ref=review_run_id, shadow_subtype=None))
            continue
        if scope == "section_only":
            section_rows = [_section_row(rule, doc, subtype_audit) for doc in documents if _clean(doc.get("chart_section_id"))]
            if not section_rows:
                raise UnsupportedScopeError("unsupported_section_scope_without_persisted_chart_section")
            rows.extend(section_rows)
            continue
        for document in documents:
            rows.append(_document_row(rule, document, subtype_audit, force_applicable=qc_type == "cross_document_qc"))
    return rows


def _document_row(
    rule: RuleEntry,
    document: dict[str, Any],
    subtype_audit: dict[str, Any],
    *,
    force_applicable: bool = False,
) -> dict[str, Any]:
    chart_document_id = _clean(document.get("chart_document_id")) or None
    subtype = _final_subtype(document, subtype_audit)
    verdict, reason, notes = ("applicable", None, None) if force_applicable else _applicability_verdict(rule, subtype)
    return _row(
        rule,
        subject_type="chart_document",
        subject_ref=chart_document_id or _clean(document.get("subject_ref")) or _clean(document.get("source_file_id")) or None,
        chart_document_id=chart_document_id,
        chart_section_id=_clean(document.get("chart_section_id")) or None,
        source_file_id=_clean(document.get("source_file_id")) or None,
        shadow_subtype=subtype,
        shadow_verdict=verdict,
        suppressed_reason=reason,
        notes=notes,
    )


def _section_row(rule: RuleEntry, document: dict[str, Any], subtype_audit: dict[str, Any]) -> dict[str, Any]:
    subtype = _final_subtype(document, subtype_audit)
    verdict, reason, notes = _applicability_verdict(rule, subtype)
    chart_section_id = _clean(document.get("chart_section_id")) or None
    return _row(
        rule,
        subject_type="section",
        subject_ref=chart_section_id,
        chart_document_id=_clean(document.get("chart_document_id")) or None,
        chart_section_id=chart_section_id,
        source_file_id=_clean(document.get("source_file_id")) or None,
        shadow_subtype=subtype,
        shadow_verdict=verdict,
        suppressed_reason=reason,
        notes=notes,
    )


def _row(
    rule: RuleEntry,
    *,
    subject_type: str,
    subject_ref: str | None,
    chart_document_id: str | None = None,
    chart_section_id: str | None = None,
    source_file_id: str | None = None,
    shadow_subtype: str | None = None,
    shadow_verdict: str = "applicable",
    suppressed_reason: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    return {
        "rule_code": _clean(rule.get("rule_code")),
        "qc_type": _clean(rule.get("qc_type")),
        "subject_type": subject_type,
        "subject_ref": subject_ref,
        "chart_document_id": chart_document_id,
        "chart_section_id": chart_section_id,
        "source_file_id": source_file_id,
        "shadow_subtype": shadow_subtype,
        "shadow_verdict": shadow_verdict,
        "suppressed_reason": suppressed_reason,
        "notes": notes,
    }


def _scope(rule: RuleEntry) -> str:
    applicability = rule.get("applicability") if isinstance(rule.get("applicability"), dict) else {}
    return _clean(applicability.get("scope")) or "listed_subtypes"


def _final_subtype(document: dict[str, Any], subtype_audit: dict[str, Any]) -> str:
    chart_document_id = _clean(document.get("chart_document_id"))
    audit = subtype_audit.get(chart_document_id) if isinstance(subtype_audit, dict) else None
    if isinstance(audit, dict):
        value = _clean(audit.get("final_subtype"))
        if value:
            return value
    subtype = document.get("subtype") if isinstance(document.get("subtype"), dict) else {}
    return _clean(subtype.get("final_subtype")) or "unknown_report"


def _applicability_verdict(rule: RuleEntry, subtype: str | None) -> tuple[str, str | None, str | None]:
    subtype = _clean(subtype) or "unknown_report"
    applicability = rule.get("applicability") if isinstance(rule.get("applicability"), dict) else {}
    scope = _clean(applicability.get("scope")) or "listed_subtypes"
    unknown_behavior = _clean(applicability.get("unknown_behavior")) or "na"
    if subtype == "unknown_report" and unknown_behavior != "run":
        return _na_verdict(rule, f"unknown_behavior:{unknown_behavior}")
    if scope == "all_subtypes":
        return "applicable", None, None
    allowed = {_clean(item) for item in applicability.get("subtypes") or [] if _clean(item)}
    if allowed and subtype not in allowed:
        return _na_verdict(rule, "subtype_not_applicable")
    return "applicable", None, None


def _na_verdict(rule: RuleEntry, notes: str) -> tuple[str, str | None, str | None]:
    if rule.get("na_is_suppressed"):
        return "suppressed", _clean(rule.get("na_suppressed_reason")) or None, notes
    return "na", None, notes


def _build_findings_subject(
    review_run_id: str,
    verifier_findings: list[dict[str, Any]],
    chart_assets: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    documents = [doc for doc in chart_assets.get("chart_documents") or [] if isinstance(doc, dict)]
    for row in verifier_findings:
        finding_id = _qc_finding_id(review_run_id, row)
        subject_type = _clean(row.get("subject_type")) or "document"
        result[finding_id] = {
            "subject_type": subject_type,
            "subject_ref": row.get("subject_ref"),
            "chart_document_id": row.get("chart_document_id"),
            "chart_section_id": row.get("chart_section_id"),
            "source_file_id": row.get("source_file_id"),
            "bundle_fingerprint": row.get("bundle_fingerprint"),
            "targets": _targets_for_row(row, documents),
        }
    return result


def _targets_for_row(row: dict[str, Any], documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if row.get("subject_type") == "bundle":
        return [
            {
                "chart_document_id": doc.get("chart_document_id"),
                "chart_section_id": doc.get("chart_section_id"),
                "source_file_id": doc.get("source_file_id"),
                "target_role": "member",
            }
            for doc in documents
            if doc.get("chart_document_id") or doc.get("chart_section_id") or doc.get("source_file_id")
        ]
    target = {
        "chart_document_id": row.get("chart_document_id"),
        "chart_section_id": row.get("chart_section_id"),
        "source_file_id": row.get("source_file_id"),
        "target_role": "primary",
    }
    return [target] if any(target.get(key) for key in ("chart_document_id", "chart_section_id", "source_file_id")) else []


def _build_evidence_anchors(review_run_id: str, verifier_findings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in verifier_findings:
        finding_id = _qc_finding_id(review_run_id, row)
        for idx, anchor in enumerate(row.get("evidence_anchors") or [], start=1):
            if not isinstance(anchor, dict):
                continue
            evidence_id = f"{finding_id}::qcev::{idx}"
            result[evidence_id] = {
                "finding_id": finding_id,
                "source_file_id": anchor.get("source_file_id"),
                "chart_document_id": anchor.get("chart_document_id"),
                "chart_section_id": anchor.get("chart_section_id"),
                "source_kind": anchor.get("source_kind"),
                "source_id": anchor.get("source_id"),
                "source_chunk_id": anchor.get("source_chunk_id"),
                # D11: the anchor index is what the compiler and the preview both
                # read, so the parse version has to survive this projection too.
                "source_parse_run_id": _qc_evidence_parse_run(anchor),
                "page_number": anchor.get("page_number"),
                "quote_text": anchor.get("quote_text"),
            }
    return result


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


def _build_findings_index(review_run_id: str, verifier_findings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in verifier_findings:
        finding_id = _qc_finding_id(review_run_id, row)
        result[finding_id] = {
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
    return result


def _build_coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    coverage = {
        "formal": {"total_pairs": 0, "pass": 0, "fail": 0, "na": 0, "blocked": 0},
        "content": {"total_pairs": 0, "confirmed": 0, "needs_review": 0, "suppressed": 0, "pass": 0},
        "cross": {"total_pairs": 0, "confirmed": 0, "needs_review": 0, "suppressed": 0, "pass": 0, "missing_required_docs": []},
        "rule_families_checked": sorted({_clean(row.get("rule_code")) for row in rows if _clean(row.get("rule_code"))}),
        "docs_covered": sorted({_clean(row.get("chart_document_id")) for row in rows if _clean(row.get("chart_document_id"))}),
        "bundles_covered": sorted({_clean(row.get("bundle_fingerprint")) for row in rows if _clean(row.get("bundle_fingerprint"))}),
    }
    for row in rows:
        qc_type = _clean(row.get("qc_type"))
        status = _clean(row.get("status"))
        verifier_status = _clean(row.get("verifier_status"))
        reason = _clean(row.get("suppressed_reason"))
        if qc_type == "form_qc":
            bucket = coverage["formal"]
            bucket["total_pairs"] += 1
            if status in {"pass", "fail", "na", "blocked"}:
                bucket[status] += 1
        elif qc_type == "content_qc":
            bucket = coverage["content"]
            bucket["total_pairs"] += 1
            if verifier_status in {"confirmed", "needs_review", "suppressed"}:
                bucket[verifier_status] += 1
            if status == "pass":
                bucket["pass"] += 1
        elif qc_type == "cross_document_qc":
            bucket = coverage["cross"]
            bucket["total_pairs"] += 1
            if verifier_status in {"confirmed", "needs_review", "suppressed"}:
                bucket[verifier_status] += 1
            if status == "pass":
                bucket["pass"] += 1
            if reason.startswith("missing_required_doc:"):
                bucket["missing_required_docs"].append({"rule_code": row.get("rule_code"), "reason": reason})
    return coverage


def _unknown_documents(chart_assets: dict[str, Any]) -> list[dict[str, Any]]:
    subtype_audit = chart_assets.get("subtype_audit_by_chart_document_id") or {}
    unknowns: list[dict[str, Any]] = []
    for document in chart_assets.get("chart_documents") or []:
        if not isinstance(document, dict):
            continue
        chart_document_id = _clean(document.get("chart_document_id"))
        audit = subtype_audit.get(chart_document_id) if isinstance(subtype_audit, dict) else None
        final_subtype = _clean((audit or {}).get("final_subtype")) if isinstance(audit, dict) else _clean((document.get("subtype") or {}).get("final_subtype") if isinstance(document.get("subtype"), dict) else "")
        if final_subtype != "unknown_report":
            continue
        payload = (audit or {}).get("audit_payload") if isinstance(audit, dict) else {}
        reason = _clean(payload.get("unknown_reason") if isinstance(payload, dict) else None) or "unknown_report"
        unknowns.append(
            {
                "chart_document_id": chart_document_id,
                "source_file_id": document.get("source_file_id"),
                "normalized_title": document.get("normalized_title"),
                "reason": reason,
            }
        )
    return unknowns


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


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()
