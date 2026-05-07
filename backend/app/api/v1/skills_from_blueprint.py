from __future__ import annotations

import hashlib
import uuid
from typing import Any
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.skill_runtime.archetypes import (
    build_linear_artifact_authoring_bundle,
    normalize_template_parameters,
)
from app.skill_runtime.blueprints import get_blueprint, list_blueprints

router = APIRouter(prefix="/skills", tags=["skills"])

_ALLOWED_BODY_FIELDS = {"target_artifact_kind", "name", "description", "template_parameters"}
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

    now = utc_now_iso()
    skill_id = str(uuid.uuid4())
    version_id = str(uuid.uuid4())
    skill_code = _unique_skill_code(conn, artifact_kind)
    name = payload.name.strip() or str(blueprint.get("title") or artifact_kind)
    description = (payload.description or str(blueprint.get("description") or "")).strip()
    authoring_bundle = build_linear_artifact_authoring_bundle(
        blueprint=blueprint,
        template_parameters=template_parameters,
    )
    compile_hash = hashlib.sha256(dumps_json(authoring_bundle).encode("utf-8")).hexdigest()
    execute(
        conn,
        """
        INSERT INTO skills(
          skill_id, skill_name, skill_code, skill_category,
          applicable_review_type, skill_scope, capability_type, status,
          updated_by, created_at, updated_at, execution_profile, publish_restricted
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
            description or str(blueprint.get("description") or name),
            "skill-builder phase1 linear_artifact archetype",
            dumps_json({}),
            dumps_json({}),
            dumps_json({"rules": [], "artifact_first": True, "builder_version": "archetype_v1", "archetype": "linear_artifact"}),
            "valid",
            dumps_json([]),
            compile_hash,
            "linear_artifact_archetype_v1",
            dumps_json(authoring_bundle),
            dumps_json(["review_artifact"]),
            1,
            "skill-builder phase1 published skill",
            now,
        ),
    )
    return ok(
        {
            "skill_id": skill_id,
            "skill_version_id": version_id,
            "skill_code": skill_code,
            "artifact_kind": artifact_kind,
            "status": "published",
        }
    )
