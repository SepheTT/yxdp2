"""MCP audit log writer — single-point, independent connection, best-effort."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text

from app.core.database_pg import get_engine

logger = logging.getLogger(__name__)


def write_audit_log_safe(
    *,
    im_platform: str,
    im_user_id: str,
    mcp_tool_name: str,
    source_skill: Optional[str] = None,
    params_hash: Optional[str] = None,
    result_status: str,
    error_code: Optional[str] = None,
    run_id: Optional[str] = None,
    matched_skill_id: Optional[str] = None,
    skill_match_method: Optional[str] = None,
    duration_ms: Optional[int] = None,
) -> None:
    """Write audit log using an independent DB connection (immediate commit).

    Does NOT accept a request-level conn — avoids being rolled back by
    deps.get_db() exception handling.

    On failure: logs exception, does NOT raise. Best-effort.
    """
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(
                text(
                    "INSERT INTO mcp_audit_log "
                    "(audit_id, im_platform, im_user_id, mcp_tool_name, source_skill, "
                    "params_hash, result_status, error_code, run_id, matched_skill_id, "
                    "skill_match_method, duration_ms, created_at) "
                    "VALUES (:audit_id, :im_platform, :im_user_id, :mcp_tool_name, :source_skill, "
                    ":params_hash, :result_status, :error_code, :run_id, :matched_skill_id, "
                    ":skill_match_method, :duration_ms, :created_at)"
                ),
                {
                    "audit_id": str(uuid.uuid4()),
                    "im_platform": im_platform,
                    "im_user_id": im_user_id,
                    "mcp_tool_name": mcp_tool_name,
                    "source_skill": source_skill,
                    "params_hash": params_hash,
                    "result_status": result_status,
                    "error_code": error_code,
                    "run_id": run_id,
                    "matched_skill_id": matched_skill_id,
                    "skill_match_method": skill_match_method,
                    "duration_ms": duration_ms,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            conn.commit()
    except Exception:
        logger.exception("Failed to write MCP audit log (best-effort, not blocking)")
