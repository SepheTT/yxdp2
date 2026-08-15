"""Shared host governance for legacy and Pi-backed Skill identity edits."""

from __future__ import annotations

from typing import Any


SKILL_IDENTITY_ARGUMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "display_name": {"type": "string"},
        "description": {"type": "string"},
    },
    "required": ["display_name", "description"],
    "additionalProperties": False,
}


def apply_skill_identity_command(candidate: dict[str, Any], arguments: dict[str, Any]) -> None:
    """Apply historical ``str(...).strip()`` normalization unchanged."""

    candidate["display_name"] = str(arguments["display_name"]).strip()
    candidate["description"] = str(arguments["description"]).strip()
