from __future__ import annotations

from datetime import datetime, timezone

from app.core.database import dumps_json, execute, utc_now_iso
from app.graph.nodes.extract_patient_facts import validate_pharmacy_core_v0_consistency
from app.graph.routers import compute_final_outcome
from app.graph.state import GraphState


def _build_platform_context(state: GraphState) -> dict | None:
    """Build a snapshot of platform substrate context for the result page."""
    authoring_bundle = state.get("skill_authoring_bundle") or {}
    doc_sections_bundle = state.get("document_sections_bundle") or {}
    extension_facts = state.get("extension_facts") or {}
    patient_facts = state.get("patient_facts") or {}
    clinical_facts = state.get("clinical_decision_facts") or {}

    if not authoring_bundle:
        return None

    context: dict = {}

    # Section schema summary (per review_type)
    for review_type, authoring in authoring_bundle.items():
        if not isinstance(authoring, dict):
            continue
        schema = authoring.get("section_schema") or {}
        sections_list = schema.get("sections") or []
        context.setdefault("section_schemas", {})[review_type] = {
            "schema_id": schema.get("schema_id"),
            "schema_name": schema.get("schema_name"),
            "section_count": len(sections_list),
        }

    # Document sections summary (per review_type)
    for review_type, bundle in doc_sections_bundle.items():
        if not isinstance(bundle, dict):
            continue
        scan = bundle.get("scan_summary") or {}
        section_details = scan.get("sections") or []
        section_names = [
            {"section_type": str(s.get("section_type", "")), "instance_name": str(s.get("section_type", ""))[:30]}
            for s in section_details if isinstance(s, dict)
        ][:30]
        # not_identified_in_file may contain dicts or strings
        raw_not_identified = scan.get("not_identified_in_file") or []
        not_identified = []
        for item in raw_not_identified[:20]:
            if isinstance(item, dict):
                not_identified.append(str(item.get("section_type") or item.get("note") or str(item))[:40])
            else:
                not_identified.append(str(item)[:40])
        context.setdefault("document_sections", {})[review_type] = {
            "sections_found": scan.get("sections_found") or scan.get("summary", {}).get("sections_found") or 0,
            "total_chars": scan.get("total_chars") or 0,
            "total_pages": scan.get("total_pages") or 0,
            "not_identified_count": len(not_identified),
            "section_names": section_names,
            "not_identified": not_identified,
        }

    # Facts summary
    # Prefer structured medications (have proper name field) over document_profile
    import re as _re
    _NOISE_PREFIXES = ("给予", "口服", "停用", "家属拒绝", "改用", "加用")
    _NON_MED_PATTERNS = _re.compile(r"(反应蛋白|二聚体|降解产物|白蛋白|血红蛋白|血小板|白细胞|红细胞)")

    def _clean_med_name(name: str) -> str:
        n = str(name).strip()
        for prefix in _NOISE_PREFIXES:
            if n.startswith(prefix):
                n = n[len(prefix):].strip()
        return n

    def _is_valid_med(name: str) -> bool:
        n = str(name).strip()
        if len(n) < 2 or len(n) > 30:
            return False
        if _NON_MED_PATTERNS.search(n):
            return False
        return True

    meds_raw = patient_facts.get("medications") or []
    dp = patient_facts.get("document_profile") or {}
    med_names_raw = dp.get("medication_names") or []

    # Use structured medications first (better quality)
    seen_meds: set[str] = set()
    medications: list[str] = []
    for m in meds_raw:
        name = _clean_med_name(m.get("name", "") if isinstance(m, dict) else m)
        if name and _is_valid_med(name) and name not in seen_meds:
            seen_meds.add(name)
            medications.append(name[:60])
    # Supplement from document_profile if structured list is sparse
    if len(medications) < 5:
        for m in med_names_raw:
            name = _clean_med_name(m)
            if name and _is_valid_med(name) and name not in seen_meds:
                seen_meds.add(name)
                medications.append(name[:60])
    medications = medications[:20]
    diag_raw = patient_facts.get("diagnoses") or []
    allergy_raw = patient_facts.get("known_allergies") or patient_facts.get("allergies") or []
    context["patient_facts_summary"] = {
        "medication_count": len(medications),
        "diagnosis_count": len(diag_raw),
        "has_allergies": bool(allergy_raw),
        "medications": medications,
        "diagnoses": [str(d.get("name", "") if isinstance(d, dict) else d)[:60] for d in diag_raw if str(d.get("name", "") if isinstance(d, dict) else d).strip()][:10],
        "allergies": [str(a)[:40] for a in (allergy_raw if isinstance(allergy_raw, list) else []) if str(a).strip()][:10],
    }
    context["clinical_facts_summary"] = {
        "has_clinical_typing": bool(clinical_facts.get("clinical_typing")),
        "has_missing_info": bool(clinical_facts.get("missing_critical_info")),
    }

    # Extension facts summary
    if extension_facts:
        ext_summary: dict = {}
        for review_type, facts in extension_facts.items():
            if not isinstance(facts, dict):
                continue
            ext_summary[review_type] = {
                ext_id: {
                    "field_count": len(fields) if isinstance(fields, dict) else 0,
                    "fields": {
                        k: (str(v)[:200] + "…" if len(str(v)) > 200 else str(v))
                        for k, v in (list(fields.items())[:10] if isinstance(fields, dict) else [])
                        if not str(k).startswith("_")
                    },
                }
                for ext_id, fields in facts.items()
                if not str(ext_id).startswith("_")
            }
        if ext_summary:
            context["extension_facts"] = ext_summary

    context["extension_facts_status"] = str(state.get("extension_facts_status") or "skipped")

    return context


def _append_pharmacy_core_consistency_warning(state: GraphState, warnings: list) -> None:
    patient_facts = state.get("patient_facts") or {}
    if not isinstance(patient_facts, dict) or not isinstance(patient_facts.get("pharmacy_core"), dict):
        return
    issues = validate_pharmacy_core_v0_consistency(patient_facts)
    if not issues:
        return
    warnings.append(
        {
            "type": "pharmacy_core_consistency_drift",
            "node": "finalize",
            "message": "patient_facts.pharmacy_core is inconsistent with top-level medication or lab facts",
            "issue_count": len(issues),
            "issues": issues[:20],
        }
    )
    state["pharmacy_core_consistency_errors"] = issues


def finalize_run(state: GraphState, conn, started_at: datetime) -> GraphState:
    errors = state.get("errors") or []
    raw_warnings = state.get("warnings") or []
    warnings = raw_warnings if isinstance(raw_warnings, list) else [raw_warnings]
    state["warnings"] = warnings
    _append_pharmacy_core_consistency_warning(state, warnings)

    if state.get("flags", {}).get("blocked", False):
        status = "blocked"
    elif errors:
        status = "failed"
    else:
        status = "success"

    report = dict(state.get("report") or {})
    table_batch_report = state.get("table_batch_report")
    if isinstance(table_batch_report, dict) and table_batch_report:
        report.pop("table_batch_report", None)
    final_outcome = str(report.get("final_outcome") or compute_final_outcome(state))
    ended_at = datetime.now(timezone.utc)
    duration_ms = int((ended_at - started_at).total_seconds() * 1000)
    derived_views = state.get("derived_views") or {}
    derived_views_status = str(state.get("derived_views_status") or "").strip().lower()
    if derived_views_status not in {"skipped", "ready", "partial", "failed"}:
        derived_views_status = "ready" if derived_views else "skipped"
    derived_views_degraded = derived_views_status in {"partial", "failed"}
    manual_review_recommended = bool(state.get("manual_review_recommended")) or derived_views_status == "failed"
    if derived_views_degraded:
        report["degraded"] = True
    if manual_review_recommended:
        report["manual_review_recommended"] = True
    derived_views_notice = str(report.get("derived_views_notice") or "").strip() or None
    # Include platform document outputs (summary/education units) in analysis
    platform_doc_outputs = state.get("platform_document_outputs") or []

    analysis_result = {
        "case_basic": state.get("case_basic") or {
            "case_id": state.get("case_id"),
            "case_version": state.get("case_version"),
        },
        "clinical_facts": state.get("clinical_decision_facts") or {},
        "findings": state.get("aggregated_findings") or state.get("findings") or [],
        "platform_document_outputs": platform_doc_outputs,
        "report": report,
        "derived_views_status": derived_views_status,
        "derived_views_notice": derived_views_notice,
        "degraded": derived_views_degraded,
        "manual_review_recommended": manual_review_recommended,
        "resource_summary": {
            "rule_asset_count": len(state.get("resolved_rule_assets") or []),
            "reference_doc_count": len((state.get("reference_scope") or {}).get("doc_ids") or []),
            "data_source_count": len(state.get("resolved_data_sources") or []),
            "derived_view_count": len(derived_views),
        },
    }
    if isinstance(table_batch_report, dict) and table_batch_report:
        analysis_result["table_batch_report"] = table_batch_report
    chart_qc_0603_result = state.get("chart_qc_0603_result")
    if isinstance(chart_qc_0603_result, dict) and chart_qc_0603_result:
        analysis_result["chart_qc_0603_result"] = chart_qc_0603_result

    # Build platform context snapshot for result page display
    platform_context = _build_platform_context(state)
    if isinstance(chart_qc_0603_result, dict) and chart_qc_0603_result:
        result_schema_version = str(state.get("result_schema_version") or "chart_qc_0603_v1")
    else:
        result_schema_version = (
            "table_batch_report_v2"
            if isinstance(table_batch_report, dict) and table_batch_report.get("schema_version") == "v2"
            else "case_platform_v1"
        )
    from app.services.common_result_exit_service import submit_legacy_review
    analysis_result = submit_legacy_review(analysis_result, run_id=state['run_id'],
        version={'skill_version_id': str(state.get('skill_version_id') or '')},
        original_input=state.get('case_basic'))
    analysis_result_json = dumps_json(analysis_result)
    if (
        isinstance(table_batch_report, dict)
        and table_batch_report.get("schema_version") == "v2"
        and len(analysis_result_json.encode("utf-8")) > 5 * 1024 * 1024
    ):
        errors.append(
            {
                "node": "finalize",
                "error_type": "table_batch_analysis_result_size_limit_exceeded",
                "message": "表格报告超过 5 MB，请拆分为多个 run。",
            }
        )
        status = "blocked"
        final_outcome = "blocked"
        report.pop("table_batch_report", None)
        report["final_outcome"] = "blocked"
        report["overall_summary"] = "表格报告超过 5 MB，请拆分为多个 run。"
        analysis_result["report"] = report
        analysis_result.pop("table_batch_report", None)
        result_schema_version = "case_platform_v1"
        analysis_result_json = dumps_json(analysis_result)

    execute(
        conn,
        """
        UPDATE review_runs
        SET status = %s,
            final_outcome = %s,
            overall_risk_level = %s,
            overall_summary = %s,
            error_text = %s,
            warning_text = %s,
            result_schema_version = %s,
            analysis_result_json = %s,
            derived_views_json = %s,
            derived_views_status = %s,
            platform_context_json = %s,
            ended_at = %s,
            duration_ms = %s
        WHERE run_id = %s
        """,
        (
            status,
            final_outcome,
            report.get("overall_risk_level"),
            report.get("overall_summary"),
            dumps_json(errors) if errors else None,
            dumps_json(warnings) if warnings else None,
            result_schema_version,
            analysis_result_json,
            dumps_json(derived_views) if derived_views else None,
            derived_views_status,
            dumps_json(platform_context) if platform_context else None,
            utc_now_iso(),
            duration_ms,
            state["run_id"],
        ),
    )

    state["status"] = status
    state["final_outcome"] = final_outcome
    return state
