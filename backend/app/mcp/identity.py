"""MCP identity resolution: im_user_bindings → McpIdentity."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import text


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
        text(
            "SELECT binding_id, im_platform, im_user_id, platform_user_id, "
            "role, display_name, is_active "
            "FROM im_user_bindings "
            "WHERE im_platform = :platform AND im_user_id = :user_id"
        ),
        {"platform": im_platform, "user_id": im_user_id},
    ).fetchone()

    if row is None:
        return None

    r = row._mapping
    if not r["is_active"]:
        return None

    return McpIdentity(
        binding_id=r["binding_id"],
        im_platform=r["im_platform"],
        im_user_id=r["im_user_id"],
        platform_user_id=r["platform_user_id"],
        role=r["role"],
        display_name=r["display_name"],
        im_subject=f"{r['im_platform']}:{r['im_user_id']}",
    )
