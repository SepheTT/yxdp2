from __future__ import annotations

from typing import Any

from app.graph.state import GraphState

ALLOWED_DRAFT_VIEWS = {
    "medication_timeline_draft",
    "risk_event_draft",
    "clinical_phase_draft",
}


def _normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _dedupe_strings(values: list[Any]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in values:
        value = _normalize_text(item)
        if not value:
            continue
        lowered = value.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        merged.append(value)
    return merged


def _requested_draft_views(state: GraphState) -> tuple[list[str], list[str], list[str]]:
    configs = state.get("skill_config_bundle") or {}
    requested: list[str] = []
    required_local: list[str] = []
    consumers: list[str] = []
    for review_type, config in configs.items():
        if not isinstance(config, dict):
            continue
        derived_cfg = config.get("derived_views") or {}
        if not isinstance(derived_cfg, dict) or not derived_cfg.get("enabled"):
            continue
        consumers.append(str(review_type))
        requested.extend(
            item for item in (derived_cfg.get("optional_views") or [])
            if item in ALLOWED_DRAFT_VIEWS
        )
        required_items = [
            item for item in (derived_cfg.get("required_local_views") or [])
            if item in ALLOWED_DRAFT_VIEWS
        ]
        required_local.extend(required_items)
        # required_local_views are also generation requests; otherwise a required view
        # declared outside optional_views would be silently skipped.
        requested.extend(required_items)
    return _dedupe_strings(requested), _dedupe_strings(required_local), _dedupe_strings(consumers)


def _medication_names(patient_facts: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for item in (patient_facts.get("medications") or []):
        if isinstance(item, dict):
            value = _normalize_text(item.get("name"))
        else:
            value = _normalize_text(item)
        if value:
            names.append(value)
    return _dedupe_strings(names)


def _stringify_course_event(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(
            part for part in [_normalize_text(item.get("time")), _normalize_text(item.get("event"))] if part
        )
    return _normalize_text(item)


def _build_medication_timeline_draft(
    patient_facts: dict[str, Any],
    clinical_facts: dict[str, Any],
) -> dict[str, Any]:
    medications = patient_facts.get("medications") or []
    course_events = patient_facts.get("course_events") or []
    medication_names = _medication_names(patient_facts)
    if not medication_names:
        raise ValueError("no medications available for medication_timeline_draft")

    event_lines = [_stringify_course_event(item) for item in course_events]
    items: list[dict[str, Any]] = []
    for med in medications:
        if isinstance(med, dict):
            drug_name = _normalize_text(med.get("name"))
            if not drug_name:
                continue
            matched_events = [
                line for line in event_lines
                if drug_name.lower() in line.lower()
            ][:4]
            items.append(
                {
                    "drug_name": drug_name,
                    "dose": _normalize_text(med.get("dose")),
                    "frequency": _normalize_text(med.get("frequency")),
                    "route": _normalize_text(med.get("route")),
                    "start_hint": _normalize_text(med.get("start")),
                    "stop_hint": _normalize_text(med.get("stop")),
                    "related_course_events": matched_events,
                    "timeline_note": matched_events[0] if matched_events else "未在病程事件中检出明确时间锚点",
                }
            )
    if not items:
        raise ValueError("normalized medication timeline is empty")

    therapy_context = list((clinical_facts.get("clinical_typing") or {}).get("therapy_context") or [])
    return {
        "view_type": "medication_timeline_draft",
        "label": "AI 归纳结果",
        "is_ai_derived": True,
        "persistence": "run_local",
        "items": items[:20],
        "summary": f"基于 {len(items)} 个用药条目归纳出的草案时间线，可用于补充阅读病程，不应视为病例真值。",
        "therapy_context": therapy_context[:8],
    }


def _build_risk_event_draft(
    patient_facts: dict[str, Any],
    clinical_facts: dict[str, Any],
) -> dict[str, Any]:
    clinical_typing = clinical_facts.get("clinical_typing") or {}
    missing_items = clinical_facts.get("missing_critical_info") or []
    flags = patient_facts.get("clinical_flags") or {}

    items: list[dict[str, Any]] = []
    if str(clinical_typing.get("gi_bleeding_event") or "").lower() == "yes":
        items.append(
            {
                "event_type": "possible_gi_bleeding",
                "severity": "high",
                "basis": ["clinical_typing.gi_bleeding_event=yes", "patient_facts.clinical_flags.has_gi_bleed_signal"],
                "draft_judgement": "存在消化道出血信号，需要结合病历原文进一步核实。",
            }
        )
    if str(clinical_typing.get("infection_event") or "").lower() == "yes":
        items.append(
            {
                "event_type": "possible_infection",
                "severity": "medium",
                "basis": ["clinical_typing.infection_event=yes"],
                "draft_judgement": "存在感染线索，可作为后续取证和解释的草案提示。",
            }
        )
    if bool(flags.get("has_worsening_neuro_signal")):
        items.append(
            {
                "event_type": "possible_neurologic_worsening",
                "severity": "high",
                "basis": ["patient_facts.clinical_flags.has_worsening_neuro_signal"],
                "draft_judgement": "存在神经功能恶化信号，建议优先回查病程记录。",
            }
        )
    for item in missing_items[:6]:
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "event_type": str(item.get("code") or "missing_critical_info"),
                "severity": str(item.get("severity") or "medium").lower() or "medium",
                "basis": [f"missing_critical_info:{_normalize_text(item.get('code'))}"],
                "draft_judgement": _normalize_text(item.get("label")) or "存在关键信息缺口",
            }
        )

    if not items:
        raise ValueError("no risk signals available for risk_event_draft")

    return {
        "view_type": "risk_event_draft",
        "label": "AI 归纳结果",
        "is_ai_derived": True,
        "persistence": "run_local",
        "items": items[:12],
        "summary": f"归纳出 {len(items[:12])} 条风险/缺口事件草案，供后续分析解释参考。",
    }


def _build_clinical_phase_draft(
    patient_facts: dict[str, Any],
    clinical_facts: dict[str, Any],
) -> dict[str, Any]:
    clinical_typing = clinical_facts.get("clinical_typing") or {}
    course_events = patient_facts.get("course_events") or []
    diagnoses = patient_facts.get("diagnoses") or []
    medications = _medication_names(patient_facts)
    missing_items = clinical_facts.get("missing_critical_info") or []

    phases: list[dict[str, Any]] = []
    first_event = _stringify_course_event(course_events[0]) if course_events else ""
    phases.append(
        {
            "phase_code": "initial_assessment",
            "phase_label": "初始评估",
            "time_hint": _normalize_text((course_events[0] or {}).get("time")) if course_events and isinstance(course_events[0], dict) else "",
            "basis": _dedupe_strings(list(diagnoses[:4]) + ([first_event] if first_event else [])),
        }
    )
    therapy_context = list(clinical_typing.get("therapy_context") or [])
    if medications or therapy_context:
        phases.append(
            {
                "phase_code": "active_management",
                "phase_label": "治疗调整期",
                "time_hint": "",
                "basis": _dedupe_strings(medications[:6] + therapy_context[:4]),
            }
        )
    if missing_items:
        phases.append(
            {
                "phase_code": "monitoring_and_reassessment",
                "phase_label": "监测与复评期",
                "time_hint": "",
                "basis": [
                    _normalize_text(item.get("label"))
                    for item in missing_items[:4]
                    if isinstance(item, dict) and _normalize_text(item.get("label"))
                ],
            }
        )
    if not phases:
        raise ValueError("no phase signals available for clinical_phase_draft")

    return {
        "view_type": "clinical_phase_draft",
        "label": "AI 归纳结果",
        "is_ai_derived": True,
        "persistence": "run_local",
        "items": phases[:6],
        "summary": "基于稳定 facts 生成的临床阶段草案，用于帮助解释当前病例所处阶段。",
    }


def _build_view(view_name: str, patient_facts: dict[str, Any], clinical_facts: dict[str, Any]) -> dict[str, Any]:
    if view_name == "medication_timeline_draft":
        return _build_medication_timeline_draft(patient_facts, clinical_facts)
    if view_name == "risk_event_draft":
        return _build_risk_event_draft(patient_facts, clinical_facts)
    if view_name == "clinical_phase_draft":
        return _build_clinical_phase_draft(patient_facts, clinical_facts)
    raise ValueError(f"unsupported derived view: {view_name}")


def derive_skill_views(state: GraphState) -> GraphState:
    requested_views, required_local_views, consumers = _requested_draft_views(state)
    if not requested_views:
        state["derived_views"] = {}
        state["derived_views_status"] = "skipped"
        return state

    patient_facts = state.get("patient_facts") or {}
    clinical_facts = state.get("clinical_decision_facts") or {}
    generated: dict[str, Any] = {}
    failures: list[dict[str, str]] = []

    for view_name in requested_views:
        try:
            generated[view_name] = _build_view(view_name, patient_facts, clinical_facts)
        except Exception as exc:  # noqa: BLE001
            failures.append(
                {
                    "view_name": view_name,
                    "error": f"{type(exc).__name__}: {str(exc)[:240]}",
                }
            )

    missing_required_views = [
        view_name
        for view_name in required_local_views
        if view_name not in generated
    ]

    if failures:
        state.setdefault("warnings", []).append(
            {
                "node": "derive_skill_views",
                "type": "derived_views_generation_degraded",
                "message": "部分或全部 V1.5 草案视图生成失败，已按稳定底座继续运行。",
                "requested_views": requested_views,
                "failed_views": failures,
                "required_local_views": required_local_views,
                "consumer_review_types": consumers,
            }
        )

    if len(generated) == len(requested_views):
        status = "ready"
    elif generated:
        status = "partial"
    else:
        status = "failed" if required_local_views else "partial"

    if missing_required_views:
        state["manual_review_recommended"] = True
        state.setdefault("warnings", []).append(
            {
                "node": "derive_skill_views",
                "type": "required_local_views_unavailable",
                "message": "声明的 required_local_views 未能生成，当前 run 已降级为仅依赖稳定底座。",
                "required_local_views": required_local_views,
                "missing_required_views": missing_required_views,
            }
        )

    state["derived_views"] = generated
    state["derived_views_status"] = status
    return state
