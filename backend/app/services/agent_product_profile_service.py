"""Human-authored Product Profile validation and persistence.

The profile is a projection of a Skill, never a separate Agent lifecycle.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.services.skill_access_policy import check_skill_edit
from app.services.skill_normalizer.restriction import consume_approval_token

SCHEMA_VERSION = "agent_product_profile_v1"
ALLOWED_FIELDS = {
    "schema_version",
    "agent_enabled",
    "display_name",
    "short_description",
    "use_cases",
    "product_category",
    "tags",
}
REQUIRED_WHEN_ENABLED = (
    "display_name",
    "short_description",
    "use_cases",
    "product_category",
    "tags",
)
PRODUCT_CATEGORIES = {
    "medication_review",
    "clinical_quality",
    "knowledge_assistance",
    "content_creation",
    "data_analysis",
    "workflow_automation",
    "general_productivity",
    "other",
}


@dataclass(frozen=True)
class ProfileValidationError:
    code: str
    path: str

    def payload(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path}


class AgentProductProfileServiceError(ValueError):
    def __init__(
        self,
        code: str,
        *,
        errors: list[ProfileValidationError] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.errors = list(errors or [])


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list, bool, int, float)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


def _error(code: str, path: str) -> ProfileValidationError:
    return ProfileValidationError(code=code, path=path)


def validate_agent_product_profile(raw: Any) -> dict[str, Any]:
    """Return a normalized profile and every precise validation error."""

    value = _json_value(raw)
    if value is None:
        return {
            "valid": False,
            "profile": None,
            "errors": [_error("agent_profile_missing", "$").payload()],
        }
    if not isinstance(value, dict):
        return {
            "valid": False,
            "profile": None,
            "errors": [_error("agent_profile_not_object", "$").payload()],
        }

    errors: list[ProfileValidationError] = []
    normalized: dict[str, Any] = {}
    for field in value:
        if field not in ALLOWED_FIELDS:
            errors.append(_error("agent_profile_unknown_field", f"$.{field}"))

    schema_version = value.get("schema_version")
    if schema_version != SCHEMA_VERSION:
        errors.append(_error("agent_profile_schema_version_invalid", "$.schema_version"))
    else:
        normalized["schema_version"] = SCHEMA_VERSION

    enabled = value.get("agent_enabled")
    if not isinstance(enabled, bool):
        errors.append(_error("agent_profile_field_type_invalid", "$.agent_enabled"))
    else:
        normalized["agent_enabled"] = enabled

    string_bounds = {
        "display_name": (2, 80),
        "short_description": (10, 240),
    }
    for field, (minimum, maximum) in string_bounds.items():
        if field not in value:
            continue
        field_value = value[field]
        if not isinstance(field_value, str):
            errors.append(_error("agent_profile_field_type_invalid", f"$.{field}"))
            continue
        trimmed = field_value.strip()
        if not minimum <= len(trimmed) <= maximum:
            errors.append(_error("agent_profile_field_length_invalid", f"$.{field}"))
            continue
        normalized[field] = trimmed

    list_rules = {
        "use_cases": (1, 5, 2, 80),
        "tags": (0, 8, 1, 30),
    }
    for field, (min_items, max_items, min_length, max_length) in list_rules.items():
        if field not in value:
            continue
        field_value = value[field]
        if not isinstance(field_value, list):
            errors.append(_error("agent_profile_field_type_invalid", f"$.{field}"))
            continue
        if not min_items <= len(field_value) <= max_items:
            errors.append(_error("agent_profile_item_count_invalid", f"$.{field}"))
        normalized_items: list[str] = []
        for index, item in enumerate(field_value):
            if not isinstance(item, str):
                errors.append(_error("agent_profile_field_type_invalid", f"$.{field}[{index}]"))
                continue
            trimmed = item.strip()
            if not min_length <= len(trimmed) <= max_length:
                errors.append(_error("agent_profile_field_length_invalid", f"$.{field}[{index}]"))
                continue
            normalized_items.append(trimmed)
        if len(normalized_items) != len(set(normalized_items)):
            errors.append(_error("agent_profile_duplicate_item", f"$.{field}"))
        normalized[field] = normalized_items

    if "product_category" in value:
        category = value["product_category"]
        if not isinstance(category, str):
            errors.append(_error("agent_profile_field_type_invalid", "$.product_category"))
        elif category not in PRODUCT_CATEGORIES:
            errors.append(_error("agent_profile_category_invalid", "$.product_category"))
        else:
            normalized["product_category"] = category

    if enabled is True:
        for field in REQUIRED_WHEN_ENABLED:
            if field not in value:
                errors.append(_error("agent_profile_field_required", f"$.{field}"))

    unique_errors: list[ProfileValidationError] = []
    seen: set[tuple[str, str]] = set()
    for item in errors:
        identity = (item.code, item.path)
        if identity not in seen:
            seen.add(identity)
            unique_errors.append(item)
    return {
        "valid": not unique_errors,
        "profile": normalized if not unique_errors else None,
        "errors": [item.payload() for item in unique_errors],
    }


def read_agent_product_profile(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT skill_id, skill_name, agent_product_profile_json,
                  owner_user_id, updated_by, publish_restricted, updated_at
             FROM skills WHERE skill_id = %s""",
        (skill_id,),
    )
    if not row:
        raise AgentProductProfileServiceError("skill_not_found")
    validation = validate_agent_product_profile(row.get("agent_product_profile_json"))
    return {
        "skill_id": skill_id,
        "skill_name": row.get("skill_name"),
        "profile": _json_value(row.get("agent_product_profile_json")),
        "validation": validation,
        "publish_restricted": bool(row.get("publish_restricted")),
        "updated_at": row.get("updated_at"),
    }


def save_agent_product_profile(
    conn: Any,
    skill_id: str,
    raw_profile: Any,
    *,
    actor: CurrentUser,
    approval_token_id: str | None = None,
) -> dict[str, Any]:
    skill = fetch_one(
        conn,
        """SELECT skill_id, skill_name, owner_user_id, updated_by,
                  publish_restricted, agent_product_profile_json
             FROM skills WHERE skill_id = %s FOR UPDATE""",
        (skill_id,),
    )
    if not skill:
        raise AgentProductProfileServiceError("skill_not_found")
    permission_error = check_skill_edit(skill, actor)
    if actor.role not in {"member", "admin"} or permission_error:
        raise AgentProductProfileServiceError("agent_profile_edit_forbidden")

    validation = validate_agent_product_profile(raw_profile)
    if not validation["valid"]:
        raise AgentProductProfileServiceError(
            "agent_profile_invalid",
            errors=[ProfileValidationError(**item) for item in validation["errors"]],
        )
    profile = dict(validation["profile"])

    previous = validate_agent_product_profile(skill.get("agent_product_profile_json"))
    previous_enabled = bool(
        previous.get("valid")
        and isinstance(previous.get("profile"), dict)
        and previous["profile"].get("agent_enabled") is True
    )
    enabling = profile.get("agent_enabled") is True and not previous_enabled
    if enabling and bool(skill.get("publish_restricted")):
        if not consume_approval_token(
            conn,
            skill_id=skill_id,
            token_id=approval_token_id,
            consumed_by=actor.user_id,
        ):
            raise AgentProductProfileServiceError("approval_token_required")

    now = utc_now_iso()
    execute(
        conn,
        """UPDATE skills
              SET agent_product_profile_json = %s::jsonb,
                  updated_by = %s,
                  updated_at = %s
            WHERE skill_id = %s""",
        (dumps_json(profile), actor.user_id, now, skill_id),
    )
    return {
        "skill_id": skill_id,
        "skill_name": skill.get("skill_name"),
        "profile": profile,
        "validation": validate_agent_product_profile(profile),
        "publish_restricted": bool(skill.get("publish_restricted")),
        "updated_by": actor.user_id,
        "updated_at": now,
    }
