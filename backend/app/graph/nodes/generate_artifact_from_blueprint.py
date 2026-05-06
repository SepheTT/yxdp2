from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.database import utc_now_iso
from app.graph.state import GraphState
from app.llm.client import get_llm_client
from app.skill_runtime.blueprints._common import (
    BLOCK_NARRATIVE,
    BLOCK_RECOMMENDATION_LIST,
    BLOCK_STRUCTURED_FIELDS,
    BLOCK_TABLE,
)

logger = logging.getLogger(__name__)


class ArtifactGenerationResult(BaseModel):
    content_json: dict[str, Any] = Field(default_factory=dict)


def _single_review_type(state: GraphState) -> str:
    review_types = [str(item) for item in (state.get("review_types") or []) if str(item).strip()]
    return review_types[0] if review_types else "medication_analysis_case_review"


def _blueprint_for_state(state: GraphState, review_type: str) -> dict[str, Any]:
    authoring_bundle = state.get("skill_authoring_bundle") or {}
    bundle = authoring_bundle.get(review_type) or {}
    blueprint = bundle.get("artifact_blueprint") if isinstance(bundle, dict) else None
    if not isinstance(blueprint, dict):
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
    try:
        parsed, llm_meta = get_llm_client().call_structured(
            task_name="generate_artifact_from_blueprint",
            context={
                "artifact_blueprint": blueprint,
                "patient_facts": state.get("patient_facts") or {},
                "clinical_facts": state.get("clinical_decision_facts") or {},
                "parsed_text": _compact_pages(state),
                "review_type": review_type,
                "run_id": state.get("run_id"),
                "source_kind": "review_run",
                "source_id": state.get("run_id"),
            },
            output_model=ArtifactGenerationResult,
            deterministic=False,
        )
        raw_generated = parsed.get("content_json") if isinstance(parsed, dict) else {}
        if not isinstance(raw_generated, dict):
            raise ValueError("artifact_generation_non_object")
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
    if output_error:
        content["_warnings"].append({"code": "artifact_generation_failed", "section_id": ""})
        content["raw_output"] = raw_generated.get("raw_output") or "artifact generation failed"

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
        }
    )

    if output_error:
        state["report"] = {
            "final_outcome": "blocked",
            "overall_summary": "artifact 生成失败：JSON 无法构造合法结构。",
            "overall_risk_level": "high",
        }
    elif warnings:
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
