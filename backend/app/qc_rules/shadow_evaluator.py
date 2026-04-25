from __future__ import annotations

from typing import Any

from app.chart_parser.subtype_router import route_chart_document_subtype
from app.qc_rules.loader import CatalogBundle, RuleEntry
from app.qc_verifier import _actions as actions
from app.qc_verifier.catalog_verifier import evaluate_catalog_verifier, verifier_failure_warning
from app.qc_verifier.er34_evaluator import evaluate_er34_with_subtype


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _normalize_title(section_file: dict[str, Any]) -> str:
    for key in ("normalized_title", "document_title", "title", "instance_name", "section_type"):
        value = _clean(section_file.get(key))
        if value:
            return value
    index = _clean(section_file.get("index"))
    return f"section_{index or '0'}"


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
    deduped: list[str] = []
    for value in ids:
        if value and value not in deduped:
            deduped.append(value)
    return deduped


def _build_classifier_input(section_file: dict[str, Any], normalized_title: str) -> dict[str, Any]:
    document: dict[str, Any] = {
        "normalized_title": normalized_title,
        "document_type": _clean(section_file.get("section_type")),
        "section_type": _clean(section_file.get("section_type")),
        "instance_name": _clean(section_file.get("instance_name")),
        "checklist_category": _clean(section_file.get("checklist_category")),
    }
    text = str(section_file.get("text") or "")
    if text:
        document["text_preview"] = text[:1200]
    return {key: value for key, value in document.items() if value}


def _context_value_by_section(
    context: dict[str, Any],
    map_name: str,
    section_ids: list[str],
) -> str | None:
    mapping = context.get(map_name)
    if not isinstance(mapping, dict):
        return None
    for section_id in section_ids:
        value = _clean(mapping.get(section_id))
        if value:
            return value
    return None


def _documents_from_state(state: dict[str, Any]) -> list[dict[str, Any]]:
    context = state.get("qc_verifier_context") if isinstance(state.get("qc_verifier_context"), dict) else {}
    bundles = state.get("document_sections_bundle") if isinstance(state.get("document_sections_bundle"), dict) else {}
    documents: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, str | None]] = set()
    for review_type, bundle in bundles.items():
        if not isinstance(bundle, dict):
            continue
        for section_file in bundle.get("section_files") or []:
            if not isinstance(section_file, dict):
                continue
            normalized_title = _normalize_title(section_file)
            section_ids = _section_ids(section_file)
            chart_document_id = _clean(section_file.get("chart_document_id")) or _context_value_by_section(
                context,
                "chart_document_id_by_section_id",
                section_ids,
            )
            source_file_id = _clean(section_file.get("source_file_id")) or _context_value_by_section(
                context,
                "source_file_id_by_section_id",
                section_ids,
            )
            subject_ref = chart_document_id or (section_ids[0] if section_ids else normalized_title)
            dedupe_key = (normalized_title, chart_document_id, subject_ref)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            classifier_input = _build_classifier_input(section_file, normalized_title)
            subtype_result = route_chart_document_subtype(classifier_input, include_inactive=True)
            documents.append(
                {
                    "review_type": str(review_type),
                    "normalized_title": normalized_title,
                    "section_ids": section_ids,
                    "chart_document_id": chart_document_id or None,
                    "source_file_id": source_file_id or None,
                    "subject_ref": subject_ref or None,
                    "classifier_input": classifier_input,
                    "shadow_subtype": subtype_result.get("final_subtype"),
                    "subtype_audit": subtype_result.get("audit_payload") or {},
                }
            )
    return documents


def _applicability_subtypes(rule: RuleEntry) -> set[str]:
    applicability = rule.get("applicability") if isinstance(rule.get("applicability"), dict) else {}
    return {str(item or "").strip() for item in applicability.get("subtypes") or [] if str(item or "").strip()}


def _unknown_behavior(rule: RuleEntry) -> str:
    applicability = rule.get("applicability") if isinstance(rule.get("applicability"), dict) else {}
    return str(applicability.get("unknown_behavior") or "na").strip() or "na"


def _na_verdict(rule: RuleEntry, *, notes: str | None = None) -> tuple[str, str | None, str | None]:
    if rule.get("na_is_suppressed"):
        return "suppressed", str(rule.get("na_suppressed_reason") or "") or None, notes
    return "na", None, notes


def _evaluate_rule_for_document(rule: RuleEntry, document: dict[str, Any]) -> dict[str, Any]:
    subtype = str(document.get("shadow_subtype") or "unknown_report")
    base = {
        "rule_code": str(rule.get("rule_code") or ""),
        "qc_type": str(rule.get("qc_type") or ""),
        "subject_type": "chart_document",
        "subject_ref": document.get("subject_ref"),
        "chart_document_id": document.get("chart_document_id"),
        "source_file_id": document.get("source_file_id"),
        "shadow_subtype": subtype,
        "shadow_verdict": "applicable",
        "suppressed_reason": None,
        "notes": None,
    }

    if subtype == "unknown_report":
        verdict, reason, notes = _na_verdict(rule, notes=f"unknown_behavior:{_unknown_behavior(rule)}")
        base["shadow_verdict"] = verdict
        base["suppressed_reason"] = reason
        base["notes"] = notes
        return base

    applicable_subtypes = _applicability_subtypes(rule)
    if applicable_subtypes and subtype not in applicable_subtypes:
        if str(rule.get("rule_code") or "") == "ER-34":
            finding = {"rule_code": "ER-34", "finding_id": f"shadow::{document.get('subject_ref') or ''}"}
            gate = evaluate_er34_with_subtype(finding, subtype, enabled=True, context=None)
            if gate.action == actions.SUPPRESS:
                base["shadow_verdict"] = "hard_gate_fail"
                base["suppressed_reason"] = gate.suppressed_reason
                base["notes"] = gate.cause
                return base
        verdict, reason, notes = _na_verdict(rule, notes="subtype_not_applicable")
        base["shadow_verdict"] = verdict
        base["suppressed_reason"] = reason
        base["notes"] = notes
        return base

    if str(rule.get("rule_code") or "") == "ER-34":
        finding = {"rule_code": "ER-34", "finding_id": f"shadow::{document.get('subject_ref') or ''}"}
        gate = evaluate_er34_with_subtype(finding, subtype, enabled=True, context=None)
        if gate.action == actions.SUPPRESS:
            base["shadow_verdict"] = "hard_gate_fail"
            base["suppressed_reason"] = gate.suppressed_reason
            base["notes"] = gate.cause
    return base


def evaluate_shadow_catalog(state: dict[str, Any], catalog: CatalogBundle) -> dict[str, Any]:
    rules = list(catalog.get("active_rules") or []) + list(catalog.get("inactive_rules") or [])
    documents = _documents_from_state(state)
    shadow_findings: list[dict[str, Any]] = []
    for rule in rules:
        for document in documents:
            shadow_findings.append(_evaluate_rule_for_document(rule, document))

    payload: dict[str, Any] = {
        "catalog_version": catalog.get("version") or "",
        "catalog_hash": catalog.get("catalog_hash") or "",
        "review_run_id": str(state.get("run_id") or ""),
        "shadow_findings": shadow_findings,
        "shadow_summary": {
            "total_rules": len(rules),
            "active_rules": len(catalog.get("active_rules") or []),
            "inactive_rules": len(catalog.get("inactive_rules") or []),
            "candidate_count": len(shadow_findings),
            "suppressed_count": sum(
                1 for item in shadow_findings if item.get("shadow_verdict") in {"suppressed", "hard_gate_fail"}
            ),
            "blocked_count": sum(1 for item in shadow_findings if item.get("shadow_verdict") == "blocked"),
            "unknown_subtype_count": sum(1 for item in shadow_findings if item.get("shadow_subtype") == "unknown_report"),
        },
        "warnings": [],
    }
    try:
        verifier_payload = evaluate_catalog_verifier(state, catalog, shadow_findings)
        payload["verifier_version"] = verifier_payload["verifier_version"]
        payload["verifier_findings"] = verifier_payload["verifier_findings"]
        payload["verifier_summary"] = verifier_payload["verifier_summary"]
        payload["warnings"].extend(verifier_payload.get("warnings") or [])
    except Exception as exc:  # noqa: BLE001 - verifier shadow failures must be soft
        payload["verifier_findings"] = []
        payload["warnings"].append(verifier_failure_warning(exc))
    return payload
