"""MCP identity resolution: im_user_bindings → McpIdentity."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class McpIdentity:
    binding_id: str
    im_platform: str
    im_user_id: str
    platform_user_id: str
    role: str  # viewer | reviewer | admin
    display_name: str | None
    im_subject: str  # f"{im_platform}:{im_user_id}"


def resolve_identity(conn, *, im_platform: str, im_user_id: str) -> Optional[McpIdentity]:
    """Look up im_user_bindings. Returns McpIdentity or None if unbound."""
    row = conn.execute(
        "SELECT binding_id, im_platform, im_user_id, platform_user_id, "
        "role, display_name, is_active "
        "FROM im_user_bindings "
        "WHERE im_platform = %s AND im_user_id = %s",
        (im_platform, im_user_id),
    ).fetchone()

    if row is None:
        return None

    if not row["is_active"]:
        return None

    return McpIdentity(
        binding_id=row["binding_id"],
        im_platform=row["im_platform"],
        im_user_id=row["im_user_id"],
        platform_user_id=row["platform_user_id"],
        role=row["role"],
        display_name=row["display_name"],
        im_subject=f"{row['im_platform']}:{row['im_user_id']}",
    )
