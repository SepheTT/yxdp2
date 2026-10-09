"""Skill access policy: owner check, code hiding, export permission."""
from __future__ import annotations

from typing import Any, Optional

from app.schemas.auth import CurrentUser

# Fields to hide from non-owner non-admin users
HIDDEN_SKILL_FIELDS = [
    "compiled_dsl_json",
    "rule_templates_json",
    "risk_mapping_rules_json",
    "logic_notes",
    "contraindication_notes",
    "input_schema_json",
    "output_schema_json",
    "agent_policy_json",
    "skill_md_path",
    "skill_md_file_id",
    "validation_messages_json",
    "bundle_root_path",
    "evidence_convergence_json",  # ECL per-skill config: private (owner-only)
    "tool_runtime_tools_json",  # Host tool authority: private (owner-only)
]


def is_skill_owner_or_admin(skill: dict, current_user: CurrentUser) -> bool:
    """Check if the current user owns the skill or is an admin."""
    owner = skill.get("owner_user_id") or skill.get("updated_by")
    return owner == current_user.user_id or current_user.role == "admin"


def filter_skill_version_fields(
    version: dict, current_user: CurrentUser, skill: dict
) -> dict:
    """Strip internal/proprietary fields from a version dict for non-owners."""
    if is_skill_owner_or_admin(skill, current_user):
        return version
    filtered = dict(version)
    for field in HIDDEN_SKILL_FIELDS:
        filtered.pop(field, None)
    # The editor sidecar contains raw authoring material. Public workflow display
    # uses the separately allowlisted snapshot, not the card request DTO.
    if isinstance(filtered.get('authoring_meta'), dict) and 'workflow_cards' in filtered['authoring_meta']:
        filtered['authoring_meta'] = {k: v for k, v in filtered['authoring_meta'].items() if k != 'workflow_cards'}
    return filtered


def check_skill_export(skill: dict, current_user: CurrentUser) -> Optional[str]:
    """Return an error message if the user may not export the skill, else None."""
    if is_skill_owner_or_admin(skill, current_user):
        return None
    return "cannot export skills you don't own"


def check_skill_edit(skill: dict, current_user: CurrentUser) -> Optional[str]:
    """Return an error message if the user may not edit the skill, else None."""
    if current_user.role == "admin":
        return None
    owner = skill.get("owner_user_id") or skill.get("updated_by")
    if owner == current_user.user_id:
        return None
    return "can only edit your own skills"
