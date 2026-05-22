#!/usr/bin/env python3
"""Run a local PDF through Medication Order Safety v0 readiness closure.

The script is intentionally sanitized. It runs parse/chunk/patient-fact
extraction, then emits only readiness counts and non-PHI execution metadata.
It never writes raw PDF text, patient identifiers, input filenames, drug names,
lab names, quotes, or raw values to the output artifact.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


from scripts.medication_order_safety_real_case_readiness import (  # noqa: E402
    ORDER_CP_ID,
    RENAL_CP_ID,
    build_readiness_report,
)
from scripts.measure_pharmacy_l1_v0_proxy import (  # noqa: E402
    UNKNOWN_VALUES,
    _is_renal_lab,
    _key_labs,
    _lab_has_value,
    _medication_orders,
    _order_has_dose,
    _order_has_frequency,
    _order_has_name,
    _order_has_route,
    _patient_basics,
    _source_backed,
)


ORDER_CORE_GAP_FIELDS = ("name", "dose", "frequency", "route", "source_refs")
RENAL_CONTEXT_FIELDS = ("age", "sex", "weight", "source_backed_renal_lab")
ORDER_SUBSET_POLICY = "complete_source_backed_orders_only"
PACKAGE_ROOT = BACKEND_ROOT / "app" / "chart_platform" / "method_packages" / "medication_order_safety_v0"

_ORDER_CONTEXT_RE = re.compile(r"(医嘱|用药|给予|予以|予|使用|应用|加用|继续|停用|处方|order)", re.IGNORECASE)
_FREQUENCY_RE = re.compile(
    r"(\bq(?:d|n|hs|am|pm|[0-9]+h)\b|\bbid\b|\btid\b|\bqid\b|每日|每天|一日|每晚|睡前|临睡前|每[0-9一二三四五六七八九十]+小时)",
    re.IGNORECASE,
)
_ROUTE_RE = re.compile(r"(\bpo\b|\biv\b|\bivgtt\b|口服|静脉|静滴|皮下|肌注|外用|雾化|鼻饲)", re.IGNORECASE)
_WEIGHT_CONTEXT_RE = re.compile(r"(体重|weight|\bkg\b|公斤)", re.IGNORECASE)
_WEIGHT_EXPLICIT_RE = re.compile(
    r"((体重|weight)[^。\n\r]{0,20}([1-9]\d{0,2}(?:\.\d+)?)\s*(kg|公斤)?|([1-9]\d{0,2}(?:\.\d+)?)\s*(kg|公斤))",
    re.IGNORECASE,
)
_WEIGHT_UNKNOWN_RE = re.compile(r"(体重|weight)[^。\n\r]{0,16}(未见|未知|不详|未测|未记录|无记录|未提供|未提及|缺失)")


def _runtime_imports() -> tuple[Any, Any, Any]:
    from app.core.config import reset_runtime_caches
    from app.graph.nodes.chunk_and_index import chunk_and_index
    from app.graph.nodes.extract_patient_facts import extract_patient_facts
    from app.graph.nodes.parse_pdf import parse_pdf

    reset_runtime_caches()
    return parse_pdf, chunk_and_index, extract_patient_facts


def _package_json(path: str) -> dict[str, Any]:
    value = json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}


def _base_state(case_pdf: Path, *, upload_filename: str, parse_strategy: str) -> dict[str, Any]:
    return {
        "run_id": "local-medication-order-safety-real-case-closure",
        "case_id": "local-sanitized-case",
        "user_id": "local-script",
        "review_types": ["medication_order_safety_review"],
        "product_id": "medication_order_safety_case_review",
        "runtime_adapter": "clinical_case",
        "runtime_options": {"_parse_strategy": parse_strategy},
        "patient_context": {
            "manual_notes": "",
            "chief_complaint": "",
            "known_allergies": "",
            "comorbidities": [],
        },
        "files": [
            {
                "file_id": "local-sanitized-file",
                "file_order": 1,
                "original_name": upload_filename,
                "stored_path": str(case_pdf),
                "storage_backend": "local",
            }
        ],
        "case_basic": {},
        "llm_events": [],
        "flags": {},
        "errors": [],
        "warnings": [],
    }


def _safe_issue_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items or []:
        node = str(item.get("node") or "unknown").strip() or "unknown"
        counts[node] = counts.get(node, 0) + 1
    return dict(sorted(counts.items()))


def _has_known_value(value: Any) -> bool:
    return str(value or "").strip().lower() not in UNKNOWN_VALUES


def _validated_manual_weight_kg(value: float | int | str | None) -> float | None:
    if value is None:
        return None
    try:
        weight = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("--manual-weight-kg must be a positive number") from exc
    if weight <= 0 or weight >= 1000:
        raise ValueError("--manual-weight-kg must be greater than 0 and less than 1000")
    return weight


def _manual_renal_context(manual_weight_kg: float | int | str | None) -> dict[str, Any]:
    manual_weight = _validated_manual_weight_kg(manual_weight_kg)
    return {
        "schema_version": "manual_renal_context/v1",
        "manual_weight_provided": manual_weight is not None,
        "manual_weight_value_omitted": True,
        "applied_to_pilot_preflight_only": manual_weight is not None,
        "not_persisted": True,
        "does_not_change_extracted_patient_facts": True,
    }


def _patient_facts_with_manual_weight(patient_facts: dict[str, Any], manual_weight_kg: float | None) -> dict[str, Any]:
    if manual_weight_kg is None or not patient_facts:
        return patient_facts
    effective = copy.deepcopy(patient_facts)
    pharmacy_core = effective.setdefault("pharmacy_core", {})
    if not isinstance(pharmacy_core, dict):
        effective["pharmacy_core"] = {}
        pharmacy_core = effective["pharmacy_core"]
    patient_basics = pharmacy_core.setdefault("patient_basics", {})
    if not isinstance(patient_basics, dict):
        pharmacy_core["patient_basics"] = {}
        patient_basics = pharmacy_core["patient_basics"]
    patient_basics["weight_kg"] = manual_weight_kg

    missingness = pharmacy_core.get("missingness")
    if isinstance(missingness, list):
        filtered_missingness: list[Any] = []
        for item in missingness:
            if isinstance(item, dict) and str(item.get("key") or "").strip() == "missing_weight":
                continue
            if isinstance(item, str) and item.strip() == "missing_weight":
                continue
            filtered_missingness.append(item)
        pharmacy_core["missingness"] = filtered_missingness
    return effective


def _source_availability_audit(parsed_text: Any) -> dict[str, Any]:
    lines = [line.strip() for line in str(parsed_text or "").splitlines() if line.strip()]
    order_context_lines = 0
    frequency_lines = 0
    route_lines = 0
    frequency_and_route_lines = 0
    order_context_with_frequency_or_route = 0
    weight_context_lines = 0
    explicit_weight_value_lines = 0
    unknown_weight_context_lines = 0
    for line in lines:
        has_order_context = bool(_ORDER_CONTEXT_RE.search(line))
        has_frequency = bool(_FREQUENCY_RE.search(line))
        has_route = bool(_ROUTE_RE.search(line))
        has_weight = bool(_WEIGHT_CONTEXT_RE.search(line))
        order_context_lines += int(has_order_context)
        frequency_lines += int(has_frequency)
        route_lines += int(has_route)
        frequency_and_route_lines += int(has_frequency and has_route)
        order_context_with_frequency_or_route += int(has_order_context and (has_frequency or has_route))
        weight_context_lines += int(has_weight)
        explicit_weight_value_lines += int(has_weight and bool(_WEIGHT_EXPLICIT_RE.search(line)))
        unknown_weight_context_lines += int(has_weight and bool(_WEIGHT_UNKNOWN_RE.search(line)))
    weight_source_status = "explicit_value_present" if explicit_weight_value_lines else "no_explicit_value_detected"
    return {
        "audit_version": "sanitized_source_availability/v1",
        "line_count": len(lines),
        "counts": {
            "order_context_lines": order_context_lines,
            "frequency_context_lines": frequency_lines,
            "route_context_lines": route_lines,
            "frequency_and_route_context_lines": frequency_and_route_lines,
            "order_context_with_frequency_or_route_lines": order_context_with_frequency_or_route,
            "weight_context_lines": weight_context_lines,
            "explicit_weight_value_context_lines": explicit_weight_value_lines,
            "unknown_weight_context_lines": unknown_weight_context_lines,
        },
        "weight_source_status": weight_source_status,
        "source_text_omitted": True,
        "source_values_omitted": True,
        "source_line_examples_omitted": True,
    }


def _order_gap_drilldown(patient_facts: dict[str, Any]) -> dict[str, Any]:
    source, orders = _medication_orders(patient_facts)
    missing_field_counts = {key: 0 for key in ORDER_CORE_GAP_FIELDS}
    complete_source_backed_orders = 0
    for order in orders:
        checks = {
            "name": _order_has_name(order),
            "dose": _order_has_dose(order),
            "frequency": _order_has_frequency(order),
            "route": _order_has_route(order),
            "source_refs": _source_backed(order),
        }
        if all(checks.values()):
            complete_source_backed_orders += 1
        for key, ok in checks.items():
            if not ok:
                missing_field_counts[key] += 1
    return {
        "source": source,
        "orders_total": len(orders),
        "complete_source_backed_orders": complete_source_backed_orders,
        "incomplete_or_unsupported_orders": max(0, len(orders) - complete_source_backed_orders),
        "missing_field_counts": dict(sorted(missing_field_counts.items())),
        "raw_order_details_omitted": True,
    }


def _renal_gap_drilldown(patient_facts: dict[str, Any]) -> dict[str, Any]:
    basics = _patient_basics(patient_facts)
    _source, labs = _key_labs(patient_facts)
    source_backed_renal_labs = sum(1 for lab in labs if _is_renal_lab(lab) and _lab_has_value(lab) and _source_backed(lab))
    missing_field_counts = {
        "age": 0 if _has_known_value(basics.get("age_years")) else 1,
        "sex": 0 if _has_known_value(basics.get("sex")) else 1,
        "weight": 0 if _has_known_value(basics.get("weight_kg")) else 1,
        "source_backed_renal_lab": 0 if source_backed_renal_labs else 1,
    }
    return {
        "source_backed_renal_labs": source_backed_renal_labs,
        "missing_field_counts": dict(sorted(missing_field_counts.items())),
        "raw_lab_details_omitted": True,
    }


def _build_gap_drilldown(patient_facts: dict[str, Any]) -> dict[str, Any]:
    if not patient_facts:
        return {
            "order_core": {"orders_total": 0, "missing_field_counts": {key: 1 for key in ORDER_CORE_GAP_FIELDS}},
            "renal_context": {"source_backed_renal_labs": 0, "missing_field_counts": {key: 1 for key in RENAL_CONTEXT_FIELDS}},
        }
    return {
        "order_core": _order_gap_drilldown(patient_facts),
        "renal_context": _renal_gap_drilldown(patient_facts),
        "privacy": "Only aggregate field-presence counts are emitted; item names, excerpts, and original values are omitted.",
    }


def _checkpoint_reasons(readiness: dict[str, Any], checkpoint_id: str) -> list[str]:
    counts = ((readiness.get("checkpoint_reason_counts") or {}).get(checkpoint_id) or {})
    return sorted(str(reason) for reason, count in counts.items() if int(count or 0) > 0)


def _build_pilot_gate(
    readiness: dict[str, Any],
    gap_drilldown: dict[str, Any],
    source_availability: dict[str, Any] | None = None,
    manual_renal_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    case_count = int(readiness.get("case_count") or 0)
    order_reasons = _checkpoint_reasons(readiness, ORDER_CP_ID)
    renal_reasons = _checkpoint_reasons(readiness, RENAL_CP_ID)
    source_availability = source_availability if isinstance(source_availability, dict) else {}
    manual_renal_context = manual_renal_context if isinstance(manual_renal_context, dict) else {}
    manual_weight_provided = bool(manual_renal_context.get("manual_weight_provided"))
    weight_source_status = str(source_availability.get("weight_source_status") or "unknown")
    order_gap = gap_drilldown.get("order_core") if isinstance(gap_drilldown.get("order_core"), dict) else {}
    complete_source_backed_orders = int(order_gap.get("complete_source_backed_orders") or 0)
    order_subset_allowed_reasons = {"missing_medication_order_core_fields"}
    order_strict_ready = case_count > 0 and not order_reasons
    order_subset_ready = (
        case_count > 0
        and complete_source_backed_orders > 0
        and set(order_reasons).issubset(order_subset_allowed_reasons)
    )
    renal_ready = case_count > 0 and not renal_reasons
    blocking_reasons: list[str] = []
    non_blocking_reasons: list[str] = []
    if case_count <= 0:
        blocking_reasons.append("no_patient_facts_extracted")
    if order_reasons and not order_subset_ready:
        blocking_reasons.append("order_core_checkpoint_not_ready")
    elif order_reasons:
        non_blocking_reasons.extend(f"order_subset_mode:{reason}" for reason in order_reasons)
    if renal_reasons:
        blocking_reasons.append("renal_context_checkpoint_not_ready")

    next_minimal_actions: list[str] = []
    if "missing_medication_order_core_fields" in order_reasons and order_subset_ready:
        next_minimal_actions.append(
            "Run order issue checks only on complete source-backed orders; incomplete or unsupported orders remain excluded or insufficient_info."
        )
    elif "missing_medication_order_core_fields" in order_reasons:
        next_minimal_actions.append(
            "Review sanitized order-core gap counts; decide whether v0 requires every emitted order to be complete or allows issue checks only on complete source-backed orders."
        )
    if "missing_source_backed_complete_order_core" in order_reasons:
        next_minimal_actions.append("Improve narrow order extraction only if the source clearly contains dose, frequency, route, and direct evidence.")
    if "missing_weight" in renal_reasons:
        if manual_weight_provided:
            next_minimal_actions.append("Manual renal weight was provided for pilot preflight; keep the source value omitted from artifacts and proceed with sanitized runtime smoke.")
        elif weight_source_status == "explicit_value_present":
            next_minimal_actions.append("A sanitized explicit weight-value pattern was detected; make a narrow weight extraction fix before rerunning renal-dose closure.")
        elif weight_source_status == "no_explicit_value_detected":
            next_minimal_actions.append("No explicit weight value was detected in source patterns; keep renal-dose checkpoint insufficient or collect weight manually.")
        else:
            next_minimal_actions.append("Confirm whether weight is absent from the source; if absent, keep renal-dose checkpoint insufficient or collect weight manually.")
    if "missing_source_backed_renal_function_lab" in renal_reasons:
        next_minimal_actions.append("Improve narrow renal-lab extraction only if the source clearly contains renal lab evidence.")

    return {
        "gate_version": "medication_order_safety_real_case_gate/v4",
        "pilot_ready": not blocking_reasons,
        "order_strict_ready": order_strict_ready,
        "order_subset_ready": order_subset_ready,
        "order_evaluation_policy": ORDER_SUBSET_POLICY if order_subset_ready and not order_strict_ready else "strict_all_orders",
        "renal_ready": renal_ready,
        "renal_weight_source_status": weight_source_status,
        "manual_weight_provided": manual_weight_provided,
        "manual_weight_value_omitted": True,
        "manual_weight_applied_to_pilot_preflight_only": manual_weight_provided,
        "blocking_reasons": sorted(set(blocking_reasons)),
        "non_blocking_reasons": sorted(set(non_blocking_reasons)),
        "order_checkpoint_reasons": order_reasons,
        "renal_checkpoint_reasons": renal_reasons,
        "next_minimal_actions": next_minimal_actions or ["Proceed to pilot run smoke with current package and sanitized artifacts."],
        "gap_drilldown_summary": {
            "orders_total": order_gap.get("orders_total"),
            "complete_source_backed_orders": complete_source_backed_orders,
            "incomplete_or_unsupported_orders": order_gap.get("incomplete_or_unsupported_orders"),
            "source_backed_renal_labs": (gap_drilldown.get("renal_context") or {}).get("source_backed_renal_labs"),
        },
    }


def _insufficient_result(checkpoint_id: str, text: str = "信息不足") -> dict[str, Any]:
    return {
        "id": checkpoint_id,
        "result": "insufficient",
        "reasoning": f"结论：[insufficient] {text}",
        "recommendation": "",
        "severity": "信息不足",
        "kb_query_hints": [],
    }


def _real_case_runtime_smoke(patient_facts: dict[str, Any]) -> dict[str, Any]:
    if not patient_facts:
        return {
            "schema_version": "medication_order_safety_real_case_runtime_smoke/v1",
            "passed": False,
            "reason": "patient_facts_absent",
            "raw_findings_omitted": True,
        }
    from app.graph.nodes.run_reasoning_units import run_reasoning_units

    schema = _package_json("source/reasoning_schema.json")
    order_gap = _order_gap_drilldown(patient_facts)
    renal_gap = _renal_gap_drilldown(patient_facts)
    renal_missing_counts = renal_gap.get("missing_field_counts") if isinstance(renal_gap.get("missing_field_counts"), dict) else {}
    expected_order = "issue" if order_gap.get("complete_source_backed_orders") else "insufficient_info"
    expected_renal = "issue" if all(int(renal_missing_counts.get(key) or 0) == 0 for key in RENAL_CONTEXT_FIELDS) else "insufficient_info"
    expected_status = {
        ORDER_CP_ID: expected_order,
        RENAL_CP_ID: expected_renal,
    }
    state = {
        "run_id": "local-medication-order-safety-real-case-runtime-smoke",
        "review_types": ["medication_order_safety_review"],
        "facts_contract_id": "pharmacy_l1_core_v0_contract",
        "current_capability_type": "medication_analysis",
        "skill_meta_bundle": {
            "medication_order_safety_review": {
                "reasoning_mode": "platform_prompt",
                "reasoning_schema": schema,
                "clinical_intent": "Sanitized real-case Medication Order Safety v0 runtime smoke.",
                "logic_notes": "Uses extracted patient_facts and patched no-PHI LLM output.",
            }
        },
        "skill_authoring_bundle": {"medication_order_safety_review": {"section_schema": {"sections": []}}},
        "document_sections_bundle": {"medication_order_safety_review": {"section_files": []}},
        "patient_facts": patient_facts,
        "clinical_decision_facts": {},
        "flags": {"blocked": False, "insufficient_info": False},
        "warnings": [],
        "errors": [],
    }
    renal_result = (
        {
            "id": RENAL_CP_ID,
            "result": "issue",
            "reasoning": "结论：[issue] Synthetic renal context runtime smoke.",
            "recommendation": "Review renal-dose context using complete source-backed renal facts.",
            "severity": "中",
            "evidence": "synthetic real-case runtime smoke evidence",
            "kb_query_hints": [],
        }
        if expected_renal == "issue"
        else _insufficient_result(RENAL_CP_ID, "renal context remains insufficient for this smoke.")
    )
    llm_payload = json.dumps(
        {
            "results": [
                {
                    "id": ORDER_CP_ID,
                    "result": "issue",
                    "reasoning": "结论：[issue] Synthetic complete-order subset runtime smoke.",
                    "recommendation": "Review complete source-backed orders only.",
                    "severity": "中",
                    "evidence": "synthetic real-case runtime smoke evidence",
                    "kb_query_hints": [],
                },
                renal_result,
            ]
        },
        ensure_ascii=False,
    )
    llm_meta = {
        "parse_ok": True,
        "checkpoint_ids": [ORDER_CP_ID, RENAL_CP_ID],
        "batch_id": "1/1",
        "model_name": "synthetic-real-case-smoke",
    }
    with patch("app.graph.nodes.run_reasoning_units._call_llm", return_value=(llm_payload, llm_meta)):
        out = run_reasoning_units(state)
    by_checkpoint: dict[str, dict[str, Any]] = {}
    for finding in out.get("findings") or []:
        if isinstance(finding, dict) and str(finding.get("_checkpoint_id") or "").strip():
            by_checkpoint[str(finding.get("_checkpoint_id"))] = finding
    actual_status = {
        checkpoint_id: str((by_checkpoint.get(checkpoint_id) or {}).get("finding_type") or "")
        for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID)
    }
    return {
        "schema_version": "medication_order_safety_real_case_runtime_smoke/v1",
        "passed": actual_status == expected_status,
        "expected_status": expected_status,
        "actual_status": actual_status,
        "finding_count": len(out.get("findings") or []),
        "warning_count": len(out.get("warnings") or []),
        "llm_patched": True,
        "synthetic_evidence_used": True,
        "raw_findings_omitted": True,
    }


def build_closure_report_from_state(
    state: dict[str, Any],
    *,
    allow_external_llm: bool,
    parse_strategy: str,
    manual_weight_kg: float | int | str | None = None,
) -> dict[str, Any]:
    patient_facts = state.get("patient_facts") if isinstance(state.get("patient_facts"), dict) else {}
    manual_weight = _validated_manual_weight_kg(manual_weight_kg)
    manual_context = _manual_renal_context(manual_weight)
    effective_patient_facts = _patient_facts_with_manual_weight(patient_facts, manual_weight)
    readiness = build_readiness_report([effective_patient_facts] if effective_patient_facts else [])
    readiness["privacy_note"] = (
        "Local readiness report only; patient identifiers, input filenames, drug names, lab names, "
        "source excerpts, and original measurement/order values are intentionally omitted."
    )
    order_status = (
        ((readiness.get("cases") or [{}])[0].get("checkpoint_readiness") or {}).get(ORDER_CP_ID) or {}
    ).get("expected_status")
    renal_status = (
        ((readiness.get("cases") or [{}])[0].get("checkpoint_readiness") or {}).get(RENAL_CP_ID) or {}
    ).get("expected_status")
    gap_drilldown = _build_gap_drilldown(effective_patient_facts)
    source_availability = _source_availability_audit(state.get("parsed_text"))
    pilot_gate = _build_pilot_gate(readiness, gap_drilldown, source_availability, manual_context)
    runtime_smoke = _real_case_runtime_smoke(effective_patient_facts)
    return {
        "schema_version": "medication_order_safety_real_case_closure/v5",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "source_kind": "local_pdf",
            "input_path_omitted": True,
            "input_filename_omitted": True,
            "upload_filename_sanitized": True,
            "raw_pdf_not_committed": True,
        },
        "runtime": {
            "parse_strategy": parse_strategy,
            "external_llm_allowed": bool(allow_external_llm),
            "default_mode": "mock_llm_no_external_call" if not allow_external_llm else "external_llm_allowed_by_user",
        },
        "extraction_summary": {
            "parse_error_count": len(state.get("errors") or []),
            "parse_warning_count": len(state.get("warnings") or []),
            "parse_error_nodes": _safe_issue_counts(state.get("errors") or []),
            "parse_warning_nodes": _safe_issue_counts(state.get("warnings") or []),
            "parsed_text_chars": len(str(state.get("parsed_text") or "")),
            "parsed_page_count": len(state.get("parsed_pages") or []),
            "chunk_count": len(state.get("chunks") or []),
            "llm_event_count": len(state.get("llm_events") or []),
            "patient_facts_present": bool(patient_facts),
            "raw_text_omitted": True,
            "raw_values_omitted": True,
        },
        "checkpoint_summary": {
            ORDER_CP_ID: order_status,
            RENAL_CP_ID: renal_status,
        },
        "pilot_gate": pilot_gate,
        "gap_drilldown": gap_drilldown,
        "source_availability": source_availability,
        "manual_renal_context": manual_context,
        "real_case_runtime_smoke": runtime_smoke,
        "readiness": readiness,
        "scope_note": (
            "Real-case pilot closure preflight only; no new L1 fields, graph branch, reasoning_mode, "
            "deterministic engine, PPI full review, DDI review, or clinical validation claim."
        ),
        "privacy_note": (
            "Output intentionally omits patient identifiers, input filenames, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def run_pdf_closure(
    case_pdf: Path,
    *,
    upload_filename: str,
    parse_strategy: str,
    allow_external_llm: bool,
    manual_weight_kg: float | int | str | None = None,
) -> dict[str, Any]:
    if not case_pdf.is_file():
        raise FileNotFoundError(f"case PDF not found: {case_pdf}")
    if not allow_external_llm:
        os.environ["LLM_MOCK_MODE"] = "true"
        os.environ["MODEL_REGISTRY_ENABLED"] = "false"

    parse_pdf, chunk_and_index, extract_patient_facts = _runtime_imports()
    state = _base_state(case_pdf, upload_filename=upload_filename, parse_strategy=parse_strategy)
    state = parse_pdf(state)
    if not state.get("errors"):
        state = chunk_and_index(state)
        state = extract_patient_facts(state)
    return build_closure_report_from_state(
        state,
        allow_external_llm=allow_external_llm,
        parse_strategy=parse_strategy,
        manual_weight_kg=manual_weight_kg,
    )


def render_markdown(report: dict[str, Any]) -> str:
    readiness = report.get("readiness") if isinstance(report.get("readiness"), dict) else {}
    extraction = report.get("extraction_summary") or {}
    checkpoint_summary = report.get("checkpoint_summary") or {}
    lines = [
        "# Medication Order Safety v0 Real-Case Closure",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Default mode: `{(report.get('runtime') or {}).get('default_mode')}`",
        f"- Parsed text chars: `{extraction.get('parsed_text_chars')}`",
        f"- Parsed pages: `{extraction.get('parsed_page_count')}`",
        f"- Chunks: `{extraction.get('chunk_count')}`",
        f"- LLM events: `{extraction.get('llm_event_count')}`",
        f"- Parse errors: `{extraction.get('parse_error_count')}`",
        f"- Parse warnings: `{extraction.get('parse_warning_count')}`",
        "",
        "## Checkpoint Summary",
        "",
    ]
    for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID):
        lines.append(f"- `{checkpoint_id}`: `{checkpoint_summary.get(checkpoint_id)}`")
    pilot_gate = report.get("pilot_gate") if isinstance(report.get("pilot_gate"), dict) else {}
    lines.extend(
        [
            "",
            "## Pilot Gate",
            "",
            f"- Pilot ready: `{bool(pilot_gate.get('pilot_ready'))}`",
            f"- Order strict ready: `{bool(pilot_gate.get('order_strict_ready'))}`",
            f"- Order subset ready: `{bool(pilot_gate.get('order_subset_ready'))}`",
            f"- Order evaluation policy: `{pilot_gate.get('order_evaluation_policy')}`",
            f"- Renal ready: `{bool(pilot_gate.get('renal_ready'))}`",
            f"- Renal weight source status: `{pilot_gate.get('renal_weight_source_status')}`",
            f"- Manual weight provided: `{bool(pilot_gate.get('manual_weight_provided'))}`",
            f"- Blocking reasons: `{json.dumps(pilot_gate.get('blocking_reasons') or [], ensure_ascii=False)}`",
            f"- Non-blocking reasons: `{json.dumps(pilot_gate.get('non_blocking_reasons') or [], ensure_ascii=False)}`",
            "",
            "### Next Minimal Actions",
            "",
        ]
    )
    for action in pilot_gate.get("next_minimal_actions") or []:
        lines.append(f"- {action}")
    lines.extend(["", "## Launch-Fact Coverage", "", "| Fact proxy | Cases | Percent |", "| --- | ---: | ---: |"])
    for key, value in sorted((readiness.get("coverage") or {}).items()):
        item = value if isinstance(value, dict) else {}
        lines.append(f"| `{key}` | {int(item.get('cases') or 0)} | {float(item.get('percent') or 0):.2f}% |")
    lines.extend(["", "## Sanitized Counts", ""])
    for item in readiness.get("cases") or []:
        counts = item.get("counts") or {}
        lines.append(
            f"- Case `{item.get('case_index')}`: orders=`{counts.get('medication_orders')}`, "
            f"complete_source_backed_orders=`{counts.get('complete_source_backed_orders')}`, "
            f"key_labs=`{counts.get('key_labs')}`, "
            f"source_backed_renal_labs=`{counts.get('source_backed_renal_labs')}`"
        )
    gap_drilldown = report.get("gap_drilldown") if isinstance(report.get("gap_drilldown"), dict) else {}
    order_gap = gap_drilldown.get("order_core") if isinstance(gap_drilldown.get("order_core"), dict) else {}
    renal_gap = gap_drilldown.get("renal_context") if isinstance(gap_drilldown.get("renal_context"), dict) else {}
    lines.extend(
        [
            "",
            "## Gap Drilldown",
            "",
            f"- Incomplete or unsupported orders: `{order_gap.get('incomplete_or_unsupported_orders')}`",
            f"- Order missing field counts: `{json.dumps(order_gap.get('missing_field_counts') or {}, ensure_ascii=False)}`",
            f"- Renal context missing field counts: `{json.dumps(renal_gap.get('missing_field_counts') or {}, ensure_ascii=False)}`",
        ]
    )
    source_availability = report.get("source_availability") if isinstance(report.get("source_availability"), dict) else {}
    manual_context = report.get("manual_renal_context") if isinstance(report.get("manual_renal_context"), dict) else {}
    lines.extend(
        [
            "",
            "## Source Availability Audit",
            "",
            f"- Sanitized line count: `{source_availability.get('line_count')}`",
            f"- Weight source status: `{source_availability.get('weight_source_status')}`",
            f"- Pattern counts: `{json.dumps(source_availability.get('counts') or {}, ensure_ascii=False)}`",
            f"- Manual renal weight provided: `{bool(manual_context.get('manual_weight_provided'))}`",
            f"- Manual renal weight value omitted: `{bool(manual_context.get('manual_weight_value_omitted'))}`",
        ]
    )
    runtime_smoke = report.get("real_case_runtime_smoke") if isinstance(report.get("real_case_runtime_smoke"), dict) else {}
    lines.extend(
        [
            "",
            "## Real-Case Runtime Smoke",
            "",
            f"- Passed: `{bool(runtime_smoke.get('passed'))}`",
            f"- Expected status: `{json.dumps(runtime_smoke.get('expected_status') or {}, ensure_ascii=False)}`",
            f"- Actual status: `{json.dumps(runtime_smoke.get('actual_status') or {}, ensure_ascii=False)}`",
            f"- Raw findings omitted: `{bool(runtime_smoke.get('raw_findings_omitted'))}`",
        ]
    )
    lines.extend(["", "## Readiness Reasons", ""])
    for checkpoint_id, counts in (readiness.get("checkpoint_reason_counts") or {}).items():
        lines.append(f"### `{checkpoint_id}`")
        if counts:
            for reason, count in sorted(counts.items()):
                lines.append(f"- `{reason}`: `{count}`")
        else:
            lines.append("- None.")
        lines.append("")
    lines.extend(
        [
            "## Scope",
            "",
            str(report.get("scope_note") or ""),
            "",
            f"Privacy: {report.get('privacy_note')}",
        ]
    )
    return "\n".join(lines) + "\n"


def write_outputs(report: dict[str, Any], output_prefix: Path) -> tuple[Path, Path]:
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = output_prefix.with_suffix(".json")
    md_path = output_prefix.with_suffix(".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-pdf", type=Path, required=True, help="Local PDF to parse. The path is never emitted.")
    parser.add_argument(
        "--upload-filename",
        default="medication-order-safety-real-case.pdf",
        help="Sanitized filename passed into the parser. The value is not emitted.",
    )
    parser.add_argument("--parse-strategy", default="legacy", choices=["legacy", "docling"], help="PDF parse strategy.")
    parser.add_argument(
        "--allow-external-llm",
        action="store_true",
        help="Allow configured external LLM calls. Default forces LLM_MOCK_MODE=true.",
    )
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-real-case-closure-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument(
        "--manual-weight-kg",
        type=float,
        default=None,
        help="Explicit pilot-preflight weight input. The numeric value is used only in-memory and omitted from artifacts.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_pdf_closure(
        args.case_pdf.expanduser().resolve(strict=False),
        upload_filename=str(args.upload_filename or "medication-order-safety-real-case.pdf"),
        parse_strategy=str(args.parse_strategy or "legacy"),
        allow_external_llm=bool(args.allow_external_llm),
        manual_weight_kg=args.manual_weight_kg,
    )
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
