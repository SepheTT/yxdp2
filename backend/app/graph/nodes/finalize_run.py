from __future__ import annotations

from datetime import datetime, timezone

from app.core.database import dumps_json, execute, utc_now_iso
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
        context.setdefault("document_sections", {})[review_type] = {
            "sections_found": scan.get("sections_found") or scan.get("summary", {}).get("sections_found") or 0,
            "total_chars": scan.get("total_chars") or 0,
            "total_pages": scan.get("total_pages") or 0,
            "not_identified_count": len(scan.get("not_identified_in_file") or []),
        }

    # Facts summary
    context["patient_facts_summary"] = {
        "medication_count": len(patient_facts.get("medications") or patient_facts.get("document_profile", {}).get("medication_names") or []),
        "diagnosis_count": len(patient_facts.get("diagnoses") or []),
        "has_allergies": bool(patient_facts.get("known_allergies") or patient_facts.get("allergies")),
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
                ext_id: {"field_count": len(fields) if isinstance(fields, dict) else 0}
                for ext_id, fields in facts.items()
                if not str(ext_id).startswith("_")
            }
        if ext_summary:
            context["extension_facts"] = ext_summary

    context["extension_facts_status"] = str(state.get("extension_facts_status") or "skipped")

    return context


def finalize_run(state: GraphState, conn, started_at: datetime) -> GraphState:
    errors = state.get("errors") or []
    warnings = state.get("warnings") or []

    if state.get("flags", {}).get("blocked", False):
        status = "blocked"
    elif errors:
        status = "failed"
    else:
        status = "success"

    report = state.get("report", {})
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

    # Build platform context snapshot for result page display
    platform_context = _build_platform_context(state)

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
            "case_platform_v1",
            dumps_json(analysis_result),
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
