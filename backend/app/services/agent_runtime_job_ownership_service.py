"""Domain-tool ownership from the existing, schema-local Node run index."""

from __future__ import annotations

import re

from app.core.config import get_settings
from app.core.database import fetch_all


def owned_tool_invocation_sql() -> str:
    """Predicate for a query with a ``domain_tool_invocations invocation`` alias.

    Node persists the operation before invoking Python. Use the run/session
    relation, not a causal entry or an attempt: malformed batches and stale
    attempts still belong to their instance and must reach its existing checks.
    No membership means no ownership, including after a runtime schema is lost.
    """
    schema = get_settings().agent_runtime_pg_schema
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
        raise ValueError("agent_runtime_pg_schema_invalid")
    return f'''EXISTS (
        SELECT 1 FROM "{schema}".agent_operation_index runtime_operation
        JOIN agent_run_bindings runtime_binding
          ON runtime_binding.run_id=runtime_operation.run_id
         AND runtime_binding.session_id=runtime_operation.session_id
        WHERE runtime_operation.run_id=invocation.run_id
    )'''


def owned_tool_invocation_ids(conn, invocation_ids: list[str]) -> list[str]:
    if not invocation_ids:
        return []
    rows = fetch_all(
        conn,
        f"""SELECT invocation.invocation_id FROM domain_tool_invocations invocation
            WHERE invocation.invocation_id=ANY(%s::uuid[])
              AND {owned_tool_invocation_sql()}""",
        (invocation_ids,),
    )
    owned = {str(row["invocation_id"]) for row in rows}
    return [invocation_id for invocation_id in invocation_ids if invocation_id in owned]
