from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.database import utc_now_iso
from app.graph.state import GraphState
from app.llm.client import get_llm_client
from app.skill_runtime.archetypes import (
    compile_decision_tree_blueprint,
    compile_linear_artifact_blueprint,
    compile_weighted_scoring_blueprint,
    generate_decision_tree_content,
    generate_weighted_scoring_content,
    is_decision_tree_bundle,
    is_linear_artifact_bundle,
    is_weighted_scoring_bundle,
)
from app.skill_runtime.blueprints._common import (
    BLOCK_NARRATIVE,
    BLOCK_RECOMMENDATION_LIST,
    BLOCK_STRUCTURED_FIELDS,
    BLOCK_TABLE,
)

logger = logging.getLogger(__name__)


class ArtifactGenerationResult(BaseModel):
    content_json: dict[str, Any] = Field(default_factory=dict)


LOCAL_FALLBACK_ARTIFACT_KINDS = {"inpatient_medication_record"}


def _single_review_type(state: GraphState) -> str:
    review_types = [str(item) for item in (state.get("review_types") or []) if str(item).strip()]
    return review_types[0] if review_types else "medication_analysis_case_review"


def _blueprint_for_state(state: GraphState, review_type: str) -> dict[str, Any]:
    authoring_bundle = state.get("skill_authoring_bundle") or {}
    bundle = authoring_bundle.get(review_type) or {}
    blueprint = bundle.get("artifact_blueprint") if isinstance(bundle, dict) else None
    if not isinstance(blueprint, dict):
        if is_decision_tree_bundle(bundle):
            return compile_decision_tree_blueprint(bundle)
        if is_weighted_scoring_bundle(bundle):
            return compile_weighted_scoring_blueprint(bundle)
        if is_linear_artifact_bundle(bundle):
            return compile_linear_artifact_blueprint(bundle)
        raise ValueError("artifact_blueprint_missing")
    return dict(blueprint)


def _default_data_for_section(section: dict[str, Any]) -> Any:
    block_type = str(section.get("block_type") or "")
    if block_type == BLOCK_TABLE:
        return {"rows": []}
    if block_type == BLOCK_STRUCTURED_FIELDS:
        return {
            str(field.get("key") or field.get("label") or f"field_{idx}"): "未在病历中明确体现"
            for idx, field in enumerate(section.get("fields") or [], start=1)
            if isinstance(field, dict)
        }
    if block_type == BLOCK_RECOMMENDATION_LIST:
        return {"items": ["请医生结合原始病历和专业判断复核。"]}
    if block_type == BLOCK_NARRATIVE:
        return {"text": "未在病历中明确体现，请医生补充或修订。"}
    return {"value": None}


def _first_text_match(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            value = " ".join(part.strip(" ：:，,。；;") for part in match.groups() if part)
            if value:
                return value
    return ""


def _stringify_fact(value: Any, fallback: str = "未在病历中明确体现") -> str:
    if value is None:
        return fallback
    if isinstance(value, list):
        values: list[str] = []
        for item in value:
            if isinstance(item, dict):
                text = str(item.get("name") or item.get("label") or item.get("value") or "").strip()
            else:
                text = str(item or "").strip()
            if text and text not in values:
                values.append(text)
        return "、".join(values) if values else fallback
    if isinstance(value, dict):
        values = [
            str(item).strip()
            for item in value.values()
            if item is not None and str(item).strip()
        ]
        return "、".join(values) if values else fallback
    text = str(value).strip()
    return text or fallback


def _sentences_with_any(parsed_text: str, keywords: list[str]) -> list[str]:
    sentences = [
        item.strip()
        for item in re.split(r"[。；;\n]+", parsed_text)
        if item.strip()
    ]
    matches: list[str] = []
    for sentence in sentences:
        compact = re.sub(r"\s+", "", sentence)
        if any(keyword and keyword in compact for keyword in keywords):
            matches.append(sentence)
    return matches[:3]


def _local_medication_rows(parsed_text: str, columns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build medication/treatment rows only from terms explicitly present in text."""
    term_groups = [
        ("抗感染", ["抗感染", "抗菌药", "抗生素"]),
        ("补液", ["补液"]),
        ("抑酸", ["抑酸", "质子泵", "PPI"]),
        ("解痉", ["解痉"]),
        ("保肝", ["保肝"]),
        ("营养支持", ["营养支持"]),
        ("降压药", ["降压药", "降压治疗"]),
        ("ERCP/内镜治疗", ["ERCP", "内镜取石", "内镜治疗"]),
        ("出院带药方案", ["带药方案", "出院带药", "带药"]),
    ]
    rows: list[dict[str, Any]] = []
    compact_text = re.sub(r"\s+", "", parsed_text)
    for label, keywords in term_groups:
        if not any(keyword in compact_text for keyword in keywords):
            continue
        source_sentences = _sentences_with_any(parsed_text, keywords)
        source_note = "；".join(source_sentences) if source_sentences else "病历文本提及该治疗"
        row: dict[str, Any] = {}
        for col in columns:
            key = str(col.get("key") or "").strip()
            if not key:
                continue
            if key == "time":
                row[key] = "病历记录期间"
            elif key == "medication":
                row[key] = label
            elif key == "dose_route":
                row[key] = "未在病历中明确体现"
            elif key == "purpose":
                row[key] = "病历文本提及该治疗，具体用药目的需医生/药师结合原始医嘱复核"
            elif key == "change_reason":
                row[key] = source_note
            else:
                row[key] = "未在病历中明确体现"
        if row:
            rows.append(row)
    if rows:
        return rows
    return [
        {
            str(col.get("key") or f"col_{idx}"): (
                "住院期间" if str(col.get("key") or "") == "time" else "未在病历中明确体现"
            )
            for idx, col in enumerate(columns, start=1)
            if isinstance(col, dict)
        }
    ]


def _local_fallback_generated_content(*, blueprint: dict[str, Any], state: GraphState) -> dict[str, Any]:
    """Create a minimal, text-grounded artifact when the remote model returns no sections."""
    artifact_kind = str(blueprint.get("artifact_kind") or "").strip()
    if artifact_kind not in LOCAL_FALLBACK_ARTIFACT_KINDS:
        raise ValueError(f"artifact_generation_empty_sections:{artifact_kind or 'unknown_artifact_kind'}")

    parsed_text = _compact_pages(state, limit=12000)
    patient = state.get("patient_facts") or {}
    clinical = state.get("clinical_decision_facts") or {}
    if not isinstance(patient, dict):
        patient = {}
    if not isinstance(clinical, dict):
        clinical = {}

    diagnoses = (
        _first_text_match(parsed_text, [r"主要诊断为([^。；\n]+)", r"出院诊断为([^。；\n]+)"])
        or _stringify_fact(patient.get("diagnoses") or patient.get("comorbidities"))
    )
    allergies = _stringify_fact(patient.get("known_allergies") or patient.get("allergies"), "")
    if not allergies and "过敏史" in parsed_text:
        allergies = "病历提及已补充过敏史，具体内容未在当前文本中明确体现"
    chief = (
        patient.get("chief_complaint")
        or _first_text_match(parsed_text, [r"主诉[:：]\s*([^。；\n]+)", r"患者因([^。；\n]+?)入院"])
    )
    profile = {
        "patient_name": _first_text_match(parsed_text, [r"姓名[:：]\s*([^\s。；,，]+)"]),
        "age": _first_text_match(parsed_text, [r"年龄[:：]\s*([0-9一二三四五六七八九十百]+岁?)"]),
        "sex": _first_text_match(parsed_text, [r"性别[:：]\s*([男女]性?|M|F|未知)"]),
        "diagnoses": diagnoses,
        "allergies": allergies or "未在病历中明确体现",
        "chief_complaint": str(chief or "未在病历中明确体现"),
    }

    sections: list[dict[str, Any]] = []
    for section in blueprint.get("sections") or []:
        if not isinstance(section, dict):
            continue
        section_id = str(section.get("section_id") or "")
        block_type = str(section.get("block_type") or BLOCK_NARRATIVE)
        data: Any
        if block_type == BLOCK_STRUCTURED_FIELDS:
            data = {}
            for field in section.get("fields") or []:
                if not isinstance(field, dict):
                    continue
                key = str(field.get("key") or field.get("label") or "").strip()
                if key:
                    data[key] = profile.get(key, "未在病历中明确体现")
        elif block_type == BLOCK_TABLE:
            data = {"rows": _local_medication_rows(parsed_text, section.get("columns") or [])}
        elif block_type == BLOCK_RECOMMENDATION_LIST:
            recommendations = [
                "本结果使用本地保底结构生成，仅用于开发环境预览；具体带药名称、剂量、疗程和随访计划必须由医生/药师结合原始病历复核。",
                "按出院医嘱执行治疗和复诊安排；若病历未明确具体方案，请人工补充后再使用。",
            ]
            if "肝功能" in parsed_text:
                recommendations.append("病历提及肝功能相关信息，建议复查或跟踪肝功能指标。")
            if "血常规" in parsed_text or "白细胞" in parsed_text:
                recommendations.append("病历提及血常规/白细胞变化，建议结合感染控制情况复核复查安排。")
            if "血压" in parsed_text or "高血压" in parsed_text:
                recommendations.append("病历提及高血压或血压管理，基础用药连续性和调整方案需医生复核。")
            data = {
                "items": recommendations
            }
        else:
            medication_rows = _local_medication_rows(parsed_text, [{"key": "medication", "label": "治疗/用药"}])
            medication_summary = "、".join(
                str(row.get("medication") or "")
                for row in medication_rows
                if row.get("medication") and str(row.get("medication")) != "未在病历中明确体现"
            )
            assessment_parts = [
                f"诊断/问题：{profile.get('diagnoses') or '未在病历中明确体现'}。",
                f"主诉/入院原因：{profile.get('chief_complaint') or '未在病历中明确体现'}。",
            ]
            if medication_summary:
                assessment_parts.append(f"病历文本明确提及的治疗/用药类别包括：{medication_summary}。")
            else:
                assessment_parts.append("病历文本未明确提及治疗/用药类别。")
            assessment_parts.append(
                "该段为本地保底生成，未推断病历未出现的药品、剂量或操作；药物治疗评价需医生/药师结合原始医嘱复核。"
            )
            assessment = "".join(assessment_parts)
            data = {"text": assessment}
        sections.append(
            {
                "section_id": section_id,
                "block_type": block_type,
                "title": str(section.get("title") or section_id),
                "data": data,
            }
        )
    return {"sections": sections}


def _has_sections(value: Any) -> bool:
    return isinstance(value, dict) and any(isinstance(item, dict) for item in value.get("sections") or [])


def _normalize_section(raw: Any, blueprint_section: dict[str, Any]) -> dict[str, Any]:
    section = dict(raw) if isinstance(raw, dict) else {}
    data = section.get("data")
    if data is None:
        data = _default_data_for_section(blueprint_section)
    return {
        "section_id": str(section.get("section_id") or blueprint_section.get("section_id") or ""),
        "block_type": str(section.get("block_type") or blueprint_section.get("block_type") or BLOCK_NARRATIVE),
        "title": str(section.get("title") or blueprint_section.get("title") or section.get("section_id") or "未命名章节"),
        "data": data,
        **({"evidence": section.get("evidence")} if isinstance(section.get("evidence"), list) else {}),
    }


def _normalize_content(
    *,
    generated: dict[str, Any],
    blueprint: dict[str, Any],
    state: GraphState,
    review_type: str,
    llm_meta: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool, list[dict[str, str]]]:
    warnings: list[dict[str, str]] = []
    sections_by_id = {
        str(section.get("section_id") or ""): section
        for section in generated.get("sections") or []
        if isinstance(section, dict)
    }

    normalized_sections: list[dict[str, Any]] = []
    for blueprint_section in blueprint.get("sections") or []:
        if not isinstance(blueprint_section, dict):
            continue
        section_id = str(blueprint_section.get("section_id") or "").strip()
        raw_section = sections_by_id.get(section_id)
        if raw_section is None:
            warnings.append({"code": "missing_required_section", "section_id": section_id})
            raw_section = {"data": {"_missing": True}}
        normalized_sections.append(_normalize_section(raw_section, blueprint_section))

    extra_sections = [
        section
        for sid, section in sections_by_id.items()
        if sid and sid not in {str(item.get("section_id") or "") for item in blueprint.get("sections") or []}
    ]
    for extra in extra_sections:
        normalized_sections.append(
            _normalize_section(
                extra,
                {
                    "section_id": extra.get("section_id"),
                    "title": extra.get("title") or extra.get("section_id"),
                    "block_type": extra.get("block_type") or BLOCK_NARRATIVE,
                },
            )
        )

    meta = {
        "blueprint_id": str(blueprint.get("blueprint_id") or blueprint.get("artifact_kind") or ""),
        "blueprint_version": int(blueprint.get("blueprint_version") or 1),
        "generated_at": utc_now_iso(),
        "model_name": str((llm_meta or {}).get("model_name") or get_settings().llm_model_name),
        "source_case_id": str(state.get("case_id") or ""),
        "source_run_id": str(state.get("run_id") or ""),
        "source_case_skill_run_id": str(
            state.get("current_case_skill_run_id")
            or (state.get("current_case_skill_run") or {}).get("case_skill_run_id")
            or ""
        ),
    }
    content = {
        "_meta": meta,
        "_warnings": warnings,
        "artifact_kind": str(blueprint.get("artifact_kind") or ""),
        "title": str(blueprint.get("title") or blueprint.get("artifact_kind") or "Artifact"),
        "sections": normalized_sections,
    }
    return content, False, warnings


def _compact_pages(state: GraphState, limit: int = 8000) -> str:
    parsed_text = str(state.get("parsed_text") or "").strip()
    if parsed_text:
        return parsed_text[:limit]
    parts: list[str] = []
    for page in state.get("parsed_pages") or []:
        if isinstance(page, dict):
            text = str(page.get("text") or page.get("content") or "").strip()
            if text:
                parts.append(text)
        if sum(len(item) for item in parts) > limit:
            break
    return "\n\n".join(parts)[:limit]


def generate_artifact_from_blueprint(state: GraphState) -> GraphState:
    review_type = _single_review_type(state)
    try:
        blueprint = _blueprint_for_state(state, review_type)
    except Exception as exc:  # noqa: BLE001
        state.setdefault("flags", {})["blocked"] = True
        state.setdefault("errors", []).append({"node": "generate_artifact_from_blueprint", "message": str(exc)})
        state["report"] = {
            "final_outcome": "blocked",
            "overall_summary": "artifact blueprint 缺失，任务阻断。",
            "overall_risk_level": "high",
        }
        return state

    state["artifact_blueprint"] = blueprint
    llm_meta: dict[str, Any] = {}
    raw_generated: dict[str, Any] = {}
    output_error = False
    used_local_fallback = False
    degraded_reason = ""
    llm_context = {
        "artifact_blueprint": blueprint,
        "patient_facts": state.get("patient_facts") or {},
        "clinical_facts": state.get("clinical_decision_facts") or {},
        "parsed_text": _compact_pages(state),
        "review_type": review_type,
        "run_id": state.get("run_id"),
        "source_kind": "review_run",
        "source_id": state.get("run_id"),
    }
    try:
        if str(blueprint.get("archetype") or "").strip() == "decision_tree":
            raw_generated = generate_decision_tree_content(blueprint=blueprint, state=state)
        elif str(blueprint.get("archetype") or "").strip() == "weighted_scoring":
            raw_generated = generate_weighted_scoring_content(blueprint=blueprint, state=state)
        else:
            parsed, llm_meta = get_llm_client().call_structured(
                task_name="generate_artifact_from_blueprint",
                context=llm_context,
                output_model=ArtifactGenerationResult,
                deterministic=False,
            )
            raw_generated = parsed.get("content_json") if isinstance(parsed, dict) else {}
            if not isinstance(raw_generated, dict):
                raise ValueError("artifact_generation_non_object")
            if not _has_sections(raw_generated):
                artifact_kind = str(blueprint.get("artifact_kind") or "").strip()
                if artifact_kind not in LOCAL_FALLBACK_ARTIFACT_KINDS:
                    raise ValueError(f"artifact_generation_empty_sections:{artifact_kind or 'unknown_artifact_kind'}")
                logger.warning("artifact generation returned no sections; using local fallback")
                used_local_fallback = True
                raw_generated = _local_fallback_generated_content(blueprint=blueprint, state=state)
    except Exception as exc:  # noqa: BLE001
        logger.warning("artifact generation failed: %s", exc)
        output_error = True
        raw_generated = {
            "sections": [],
            "raw_output": str(exc),
        }

    content, _, warnings = _normalize_content(
        generated=raw_generated,
        blueprint=blueprint,
        state=state,
        review_type=review_type,
        llm_meta=llm_meta,
    )
    structural_warnings = list(warnings)
    generated_warnings = raw_generated.get("_warnings") if isinstance(raw_generated.get("_warnings"), list) else []
    for warning in generated_warnings:
        if isinstance(warning, dict):
            content["_warnings"].append(warning)
    degraded_reason = str(raw_generated.get("_degraded_reason") or "").strip()
    if output_error:
        content["_warnings"].append({"code": "artifact_generation_failed", "section_id": ""})
        content["raw_output"] = raw_generated.get("raw_output") or "artifact generation failed"
    elif used_local_fallback:
        content["_warnings"].append({"code": "artifact_generation_used_local_fallback", "section_id": ""})
        content.setdefault("_meta", {})["degraded_reason"] = "local_fallback"
    elif degraded_reason:
        content.setdefault("_meta", {})["degraded_reason"] = degraded_reason

    meta_bundle = state.get("skill_meta_bundle") or {}
    skill_id = str((meta_bundle.get(review_type) or {}).get("skill_id") or state.get("current_skill_id") or "")
    state.setdefault("platform_document_outputs", []).append(
        {
            "review_type": review_type,
            "skill_id": skill_id,
            "artifact_kind": str(blueprint.get("artifact_kind") or ""),
            "title": str(blueprint.get("title") or ""),
            "output": content,
            "error": output_error,
            "degraded": bool(used_local_fallback or degraded_reason),
        }
    )

    if output_error:
        state["report"] = {
            "final_outcome": "blocked",
            "overall_summary": "artifact 生成失败：JSON 无法构造合法结构。",
            "overall_risk_level": "high",
        }
    elif used_local_fallback or degraded_reason:
        summary = (
            f"{blueprint.get('title') or 'Artifact'} 输入信息不足，请补充病历文本后重新运行。"
            if degraded_reason == "decision_tree_no_parsed_text"
            else f"{blueprint.get('title') or 'Artifact'} 使用关键词决策树演示生成，请医生/药师重点复核。"
            if degraded_reason == "decision_tree_keyword_scan_demo"
            else f"{blueprint.get('title') or 'Artifact'} 未提供可评分字段，请补充资料后重新运行。"
            if degraded_reason == "weighted_scoring_no_input_values"
            else f"{blueprint.get('title') or 'Artifact'} 使用本地保底结构生成，请医生/药师重点复核。"
        )
        state["report"] = {
            "final_outcome": "insufficient_info",
            "overall_summary": summary,
            "overall_risk_level": "medium",
        }
    elif structural_warnings:
        state["report"] = {
            "final_outcome": "insufficient_info",
            "overall_summary": f"{blueprint.get('title') or 'Artifact'} 部分章节缺失，请医生补充。",
            "overall_risk_level": "medium",
        }
    else:
        state["report"] = {
            "final_outcome": "normal",
            "overall_summary": f"已生成{blueprint.get('title') or 'Artifact'} artifact。",
            "overall_risk_level": "low",
        }
    return state
