from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import get_db, require_role
from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.skill_runtime.archetypes import (
    build_decision_tree_authoring_bundle,
    build_linear_artifact_authoring_bundle,
    build_weighted_scoring_authoring_bundle,
    decision_tree_template,
    normalize_template_parameters,
    weighted_scoring_template,
)
from app.skill_runtime.blueprints import get_blueprint, list_blueprints

router = APIRouter(prefix="/skills", tags=["skills"])

CHAT_DRAFT_MAX_LENGTH = 12000
_ALLOWED_BODY_FIELDS = {"target_artifact_kind", "name", "description", "template_parameters"}
_CHAT_DRAFT_ALLOWED_BODY_FIELDS = {
    "target_artifact_kind",
    "conversation_text",
    "name",
    "description",
    "template_parameters",
}
_FORBIDDEN_BODY_FIELDS = {
    "applicable_review_type",
    "capability_type",
    "execution_profile",
    "skill_scope",
    "status",
    "skill_category",
    "skill_code",
}


class CreateSkillFromBlueprintRequest(BaseModel):
    target_artifact_kind: str
    name: str
    description: Optional[str] = None
    template_parameters: Optional[dict[str, Any]] = None


class CreateSkillFromChatDraftRequest(BaseModel):
    target_artifact_kind: str = "inpatient_medication_record"
    conversation_text: str = Field(..., max_length=CHAT_DRAFT_MAX_LENGTH)
    name: Optional[str] = None
    description: Optional[str] = None
    template_parameters: Optional[dict[str, Any]] = None


class CreateSkillFromDecisionTreeTemplateRequest(BaseModel):
    template_id: str = "ppi_sup_decision_tree_v1"
    name: Optional[str] = None
    description: Optional[str] = None


class CreateSkillFromWeightedScoringTemplateRequest(BaseModel):
    template_id: str = "centralized_procurement_weighted_scoring_v1"
    name: Optional[str] = None
    description: Optional[str] = None


def _unique_skill_code(conn: Any, artifact_kind: str) -> str:
    prefix = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in artifact_kind.lower()).strip("_")
    prefix = prefix or "artifact_skill"
    for _ in range(8):
        code = f"{prefix}_{uuid.uuid4().hex[:8]}"
        if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code = %s", (code,)):
            return code
    raise HTTPException(status_code=409, detail="skill_code_collision")


def _authoring_bundle(blueprint: dict[str, Any]) -> dict[str, Any]:
    return build_linear_artifact_authoring_bundle(blueprint=blueprint)


def _infer_specialty_focus(text: str) -> str:
    compact = re.sub(r"\s+", "", text)
    specialty_keywords = (
        ("neurology", ("脑卒中", "卒中", "神经", "抗栓", "溶栓", "NIHSS", "脑梗", "脑出血")),
        ("cardiology", ("心衰", "心力衰竭", "冠心病", "房颤", "高血压", "心血管", "抗凝")),
        ("gastroenterology", ("消化", "肝胆", "胆道", "胆管", "胆囊", "肝功能", "胃肠", "PPI")),
        ("icu", ("ICU", "重症", "休克", "机械通气", "血管活性", "感染性休克")),
    )
    for value, keywords in specialty_keywords:
        if any(keyword in compact for keyword in keywords):
            return value
    return "general_inpatient_pharmacy"


def _infer_attention_points(text: str) -> list[str]:
    compact = re.sub(r"\s+", "", text)
    candidates = (
        ("用药时间轴", ("时间轴", "用药过程", "住院用药", "药历", "药物治疗经过")),
        ("治疗目标与疗效", ("疗效", "治疗目标", "治疗方案", "治疗评价", "方案评价")),
        ("肝肾功能", ("肝肾功能", "肝功能", "肾功能", "肌酐", "eGFR", "ALT", "AST")),
        ("出院带药与随访", ("出院", "带药", "随访", "复查")),
        ("用药调整建议", ("调整", "优化", "剂量", "给药途径", "疗程")),
        ("不良反应与相互作用", ("不良反应", "相互作用", "过敏", "出血", "低血糖")),
        ("监测计划", ("监测", "预警", "复查", "指标")),
        ("患者教育", ("教育", "依从性", "生活管理", "家属")),
    )
    points: list[str] = []
    for label, keywords in candidates:
        if any(keyword in compact for keyword in keywords) and label not in points:
            points.append(label)
    return points[:6] or ["用药时间轴", "治疗目标与疗效"]


def _title_from_chat_draft(text: str, blueprint: dict[str, Any], explicit_name: str | None) -> str:
    explicit = str(explicit_name or "").strip()
    if explicit:
        return explicit[:80]
    compact = re.sub(r"\s+", "", text)
    if "脑卒中" in compact or "卒中" in compact:
        return "脑卒中住院药历生成"
    if "心衰" in compact or "心力衰竭" in compact:
        return "心衰住院药历生成"
    if "ICU" in compact or "重症" in compact:
        return "重症住院药历生成"
    return f"{blueprint.get('title') or '临床文书'}生成"


def _description_from_chat_draft(text: str, blueprint: dict[str, Any], explicit_description: str | None) -> str:
    explicit = str(explicit_description or "").strip()
    if explicit:
        return explicit[:500]
    return f"根据创作对话固化的 {blueprint.get('title') or 'artifact'} skill。{blueprint.get('description') or ''}".strip()


def derive_chat_draft_skill_payload(
    *,
    conversation_text: str,
    blueprint: dict[str, Any],
    name: str | None = None,
    description: str | None = None,
    template_parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    text = str(conversation_text or "").strip()
    if not text:
        raise ValueError("chat_draft_text_required")
    if len(text) > CHAT_DRAFT_MAX_LENGTH:
        raise ValueError("chat_draft_text_too_long")
    derived_params: dict[str, Any] = {
        "specialty_focus": _infer_specialty_focus(text),
        "attention_points": _infer_attention_points(text),
        "allow_section_toggle": False,
    }
    explicit_params = normalize_template_parameters(template_parameters)
    for key, value in explicit_params.items():
        if key == "attention_points" and value:
            merged: list[str] = []
            for item in list(value) + list(derived_params.get("attention_points") or []):
                item_text = str(item or "").strip()
                if item_text and item_text not in merged:
                    merged.append(item_text)
            derived_params[key] = merged[:12]
        else:
            derived_params[key] = value
    return {
        "name": _title_from_chat_draft(text, blueprint, name),
        "description": _description_from_chat_draft(text, blueprint, description),
        "template_parameters": normalize_template_parameters(derived_params),
    }


def _persist_artifact_skill(
    *,
    conn: Any,
    current_user: CurrentUser,
    artifact_kind: str,
    authoring_bundle: dict[str, Any],
    name: str,
    description: str,
    authoring_source: str,
    logic_notes: str,
    release_note: str,
) -> dict[str, Any]:
    now = utc_now_iso()
    skill_id = str(uuid.uuid4())
    version_id = str(uuid.uuid4())
    skill_code = _unique_skill_code(conn, artifact_kind)
    compile_hash = hashlib.sha256(dumps_json(authoring_bundle).encode("utf-8")).hexdigest()
    archetype = str(authoring_bundle.get("archetype") or "artifact")
    execute(
        conn,
        """
        INSERT INTO skills(
          skill_id, skill_name, skill_code, skill_category,
          applicable_review_type, skill_scope, capability_type, status,
          updated_by, visibility_scope, created_at, updated_at, execution_profile, publish_restricted
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            skill_id,
            name,
            skill_code,
            "drug",
            "medication_analysis_case_review",
            "case",
            "medication_analysis",
            "published",
            current_user.user_id,
            "user",
            now,
            now,
            "medical_strict",
            False,
        ),
    )
    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          skill_config_json, reasoning_schema_json, compiled_dsl_json,
          validation_result, validation_messages_json, method_compile_hash,
          authoring_source, authoring_bundle_json, output_object_types_json,
          is_published, release_note, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version_id,
            skill_id,
            "v1",
            description or str(authoring_bundle.get("description") or name),
            logic_notes,
            dumps_json({}),
            dumps_json({}),
            dumps_json({"rules": [], "artifact_first": True, "builder_version": "archetype_v1", "archetype": archetype}),
            "valid",
            dumps_json([]),
            compile_hash,
            authoring_source,
            dumps_json(authoring_bundle),
            dumps_json(["review_artifact"]),
            1,
            release_note,
            now,
        ),
    )
    return {
        "skill_id": skill_id,
        "skill_version_id": version_id,
        "skill_code": skill_code,
        "artifact_kind": artifact_kind,
        "archetype": archetype,
        "status": "published",
    }


def _persist_linear_artifact_skill(
    *,
    conn: Any,
    current_user: CurrentUser,
    artifact_kind: str,
    blueprint: dict[str, Any],
    name: str,
    description: str,
    template_parameters: dict[str, Any],
    authoring_source: str,
    logic_notes: str,
    release_note: str,
    derivation_method: dict[str, Any] | None = None,
) -> dict[str, Any]:
    authoring_bundle = build_linear_artifact_authoring_bundle(
        blueprint=blueprint,
        template_parameters=template_parameters,
    )
    if derivation_method:
        authoring_bundle.setdefault("local_extensions", []).append(
            {
                "id": "derivation_method",
                "applies_to": "template_parameters",
                "content": derivation_method,
            }
        )
    return _persist_artifact_skill(
        conn=conn,
        current_user=current_user,
        artifact_kind=artifact_kind,
        authoring_bundle=authoring_bundle,
        name=name,
        description=description,
        authoring_source=authoring_source,
        logic_notes=logic_notes,
        release_note=release_note,
    )


def _persist_decision_tree_skill(
    *,
    conn: Any,
    current_user: CurrentUser,
    template_id: str,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    template = decision_tree_template(template_id)
    title = str(name or template["title"]).strip()
    desc = str(description or template["description"]).strip()
    authoring_bundle = build_decision_tree_authoring_bundle(
        template_id=template_id,
        name=title,
        description=desc,
    )
    result = _persist_artifact_skill(
        conn=conn,
        current_user=current_user,
        artifact_kind=str(template["artifact_kind"]),
        authoring_bundle=authoring_bundle,
        name=title,
        description=desc,
        authoring_source="decision_tree_archetype_v1",
        logic_notes="skill-builder phase3a decision_tree archetype",
        release_note="skill-builder phase3a decision_tree published skill",
    )
    return {
        **result,
        "template_id": template_id,
    }


def _persist_weighted_scoring_skill(
    *,
    conn: Any,
    current_user: CurrentUser,
    template_id: str,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    template = weighted_scoring_template(template_id)
    title = str(name or template["title"]).strip()
    desc = str(description or template["description"]).strip()
    authoring_bundle = build_weighted_scoring_authoring_bundle(
        template_id=template_id,
        name=title,
        description=desc,
    )
    result = _persist_artifact_skill(
        conn=conn,
        current_user=current_user,
        artifact_kind=str(template["artifact_kind"]),
        authoring_bundle=authoring_bundle,
        name=title,
        description=desc,
        authoring_source="weighted_scoring_archetype_v1",
        logic_notes="skill-builder phase4a weighted_scoring archetype",
        release_note="skill-builder phase4a weighted_scoring published skill",
    )
    return {
        **result,
        "template_id": template_id,
    }


@router.get("/blueprints")
def list_artifact_blueprints(
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    _ = current_user
    return ok({"items": list_blueprints()})


@router.post("/from-blueprint")
async def create_skill_from_blueprint(
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted((set(body) - _ALLOWED_BODY_FIELDS) | (set(body) & _FORBIDDEN_BODY_FIELDS))
    if unsupported:
        raise HTTPException(
            status_code=400,
            detail={"code": "unsupported_field", "fields": unsupported},
        )

    payload = CreateSkillFromBlueprintRequest.model_validate(body)
    artifact_kind = payload.target_artifact_kind.strip()
    blueprint = get_blueprint(artifact_kind)
    if not blueprint:
        raise HTTPException(status_code=404, detail={"code": "blueprint_not_found", "artifact_kind": artifact_kind})
    try:
        template_parameters = normalize_template_parameters(payload.template_parameters)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc

    name = payload.name.strip() or str(blueprint.get("title") or artifact_kind)
    description = (payload.description or str(blueprint.get("description") or "")).strip()
    return ok(_persist_linear_artifact_skill(
        conn=conn,
        current_user=current_user,
        artifact_kind=artifact_kind,
        blueprint=blueprint,
        name=name,
        description=description,
        template_parameters=template_parameters,
        authoring_source="linear_artifact_archetype_v1",
        logic_notes="skill-builder phase1 linear_artifact archetype",
        release_note="skill-builder phase1 published skill",
        derivation_method=None,
    ))


@router.post("/from-chat-draft")
async def create_skill_from_chat_draft(
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted((set(body) - _CHAT_DRAFT_ALLOWED_BODY_FIELDS) | (set(body) & _FORBIDDEN_BODY_FIELDS))
    if unsupported:
        raise HTTPException(
            status_code=400,
            detail={"code": "unsupported_field", "fields": unsupported},
        )
    if "conversation_text" not in body:
        raise HTTPException(status_code=400, detail={"code": "chat_draft_text_required"})
    raw_conversation_text = body.get("conversation_text")
    if isinstance(raw_conversation_text, str) and len(raw_conversation_text) > CHAT_DRAFT_MAX_LENGTH:
        raise HTTPException(status_code=400, detail={"code": "chat_draft_text_too_long"})
    try:
        payload = CreateSkillFromChatDraftRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_chat_draft_request", "errors": exc.errors()}) from exc
    if not payload.conversation_text.strip():
        raise HTTPException(status_code=400, detail={"code": "chat_draft_text_required"})
    artifact_kind = payload.target_artifact_kind.strip() or "inpatient_medication_record"
    if artifact_kind != "inpatient_medication_record":
        raise HTTPException(status_code=400, detail={"code": "unsupported_chat_draft_artifact_kind", "artifact_kind": artifact_kind})
    blueprint = get_blueprint(artifact_kind)
    if not blueprint:
        raise HTTPException(status_code=404, detail={"code": "blueprint_not_found", "artifact_kind": artifact_kind})
    try:
        draft = derive_chat_draft_skill_payload(
            conversation_text=payload.conversation_text,
            blueprint=blueprint,
            name=payload.name,
            description=payload.description,
            template_parameters=payload.template_parameters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
    result = _persist_linear_artifact_skill(
        conn=conn,
        current_user=current_user,
        artifact_kind=artifact_kind,
        blueprint=blueprint,
        name=draft["name"],
        description=draft["description"],
        template_parameters=draft["template_parameters"],
        authoring_source="chat_solidified_linear_artifact_v1",
        logic_notes="skill-builder phase2 chat solidified linear_artifact archetype",
        release_note="skill-builder phase2 chat solidified published skill",
        derivation_method={"method": "keyword_heuristic", "builder": "chat_solidified_v1"},
    )
    return ok({
        **result,
        "derived": draft,
    })


@router.post("/from-decision-tree-template")
async def create_skill_from_decision_tree_template(
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    allowed = {"template_id", "name", "description"}
    unsupported = sorted((set(body) - allowed) | (set(body) & _FORBIDDEN_BODY_FIELDS))
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    payload = CreateSkillFromDecisionTreeTemplateRequest.model_validate(body)
    template_id = str(payload.template_id or "").strip() or "ppi_sup_decision_tree_v1"
    try:
        result = _persist_decision_tree_skill(
            conn=conn,
            current_user=current_user,
            template_id=template_id,
            name=payload.name,
            description=payload.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
    return ok(result)


@router.post("/from-weighted-scoring-template")
async def create_skill_from_weighted_scoring_template(
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    allowed = {"template_id", "name", "description"}
    unsupported = sorted((set(body) - allowed) | (set(body) & _FORBIDDEN_BODY_FIELDS))
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    payload = CreateSkillFromWeightedScoringTemplateRequest.model_validate(body)
    template_id = str(payload.template_id or "").strip() or "centralized_procurement_weighted_scoring_v1"
    try:
        result = _persist_weighted_scoring_skill(
            conn=conn,
            current_user=current_user,
            template_id=template_id,
            name=payload.name,
            description=payload.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
    return ok(result)
