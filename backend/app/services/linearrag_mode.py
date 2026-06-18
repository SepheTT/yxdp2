from __future__ import annotations


def get_linearrag_general_mode(skill_ids: list[str], kb_scope: str) -> str:
    from app.core.config import get_settings

    s = get_settings()
    if not s.feature_linearrag_general_enabled:
        return "off"
    if s.linearrag_general_mode == "off":
        return "off"
    if not skill_ids:
        return "off"

    if s.linearrag_general_skill_allowlist:
        allowed = frozenset(
            x.strip() for x in s.linearrag_general_skill_allowlist.split(",") if x.strip()
        )
        if kb_scope != "selected_skills":
            return "off"
        if not any(sid in allowed for sid in skill_ids):
            return "off"

    return s.linearrag_general_mode
