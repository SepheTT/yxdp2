"""MCP tool gate: whitelist + role hierarchy + source_skill matrix."""
from __future__ import annotations

GLOBAL_WHITELIST = {
    "search_kb", "create_review", "get_review_status",
    "get_review_report", "list_reviews", "list_analysis_skills",
    "run_general_task", "get_general_task_status", "list_available_skills",
    "upload_file",
}
# list_skills intentionally excluded — default off, Phase 1 unreachable.

ROLE_GATE: dict[str, str] = {
    "search_kb": "viewer",
    "get_review_status": "viewer",
    "get_review_report": "viewer",
    "list_reviews": "viewer",
    "create_review": "member",
    "run_general_task": "member",
    "get_general_task_status": "viewer",
    "list_available_skills": "member",
    "list_analysis_skills": "viewer",
    "upload_file": "member",
    "list_skills": "viewer",
}

SOURCE_SKILL_MATRIX: dict[str, set[str]] = {
    "review-assistant": {"create_review", "get_review_status", "get_review_report", "list_reviews", "list_analysis_skills"},
    "kb-search": {"search_kb"},
    "general-task": {"run_general_task", "get_general_task_status", "list_available_skills", "upload_file"},
}

ROLE_HIERARCHY: dict[str, int] = {"viewer": 0, "member": 1, "admin": 2}  # was reviewer→member


def check_tool_gate(*, tool_name: str, role: str, source_skill: str | None) -> str | None:
    """Check tool access. Returns None if allowed, else error_code string.

    Order: whitelist → source_skill validity → matrix → role gate.
    """
    # 1. Global whitelist
    if tool_name not in GLOBAL_WHITELIST:
        return "FORBIDDEN"

    # 2. source_skill validity
    if not source_skill:
        return "UNKNOWN_SOURCE_SKILL"
    if source_skill not in SOURCE_SKILL_MATRIX:
        return "UNKNOWN_SOURCE_SKILL"

    # 3. source_skill → tool matrix
    allowed_tools = SOURCE_SKILL_MATRIX[source_skill]
    if tool_name not in allowed_tools:
        return "SKILL_TOOL_MISMATCH"

    # 4. Role gate
    min_role = ROLE_GATE.get(tool_name)
    if min_role is None:
        return "FORBIDDEN"
    caller_level = ROLE_HIERARCHY.get(role, -1)
    required_level = ROLE_HIERARCHY.get(min_role, 999)
    if caller_level < required_level:
        return "FORBIDDEN"

    return None
