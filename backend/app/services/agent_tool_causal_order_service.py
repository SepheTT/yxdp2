"""Authoritative causal ordering for native Agent tool receipts.

The Node runtime persists the assistant entry that owns a tool batch before the
Python gateway records any invocation from that batch.  ``agent_entries.seq``
is therefore the durable Host order; invocation timestamps and UUIDs are not.
"""
from __future__ import annotations

import re
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all


class AgentToolCausalOrderError(ValueError):
    pass


def causally_ordered_tool_rows(
    conn: Any,
    *,
    run_id: str,
    attempt_id: str,
    tool_name: str | None = None,
    exclude_invocation_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return tool rows in the owning Node entry order, failing closed.

    Every invocation must map back to exactly one message entry in the bound
    runtime session.  Batch position orders calls within that entry.
    """

    schema = get_settings().agent_runtime_pg_schema
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
        raise AgentToolCausalOrderError("agent_runtime_pg_schema_invalid")
    predicates = ["invocation.run_id=%s", "invocation.attempt_id=%s"]
    params: list[Any] = [run_id, attempt_id]
    if tool_name is not None:
        predicates.append("invocation.tool_name=%s")
        params.append(tool_name)
    if exclude_invocation_id is not None:
        predicates.append("invocation.invocation_id<>%s")
        params.append(exclude_invocation_id)
    rows = fetch_all(
        conn,
        f"""SELECT invocation.invocation_id,invocation.run_id,invocation.attempt_id,
                   invocation.tool_batch_id,invocation.tool_batch_size,
                   invocation.tool_batch_index,invocation.tool_name,invocation.args_hash,
                   invocation.created_at AS invocation_created_at,
                   binding.session_id AS runtime_session_id,
                   entry.seq AS causal_entry_seq,entry.entry_type AS causal_entry_type,
                   job.state AS job_state,
                   receipt.receipt_id,receipt.status,receipt.effect_committed,receipt.error_code,
                   receipt.termination_eligible,receipt.result_json,
                   receipt.business_refs,receipt.evidence_refs,receipt.artifact_refs
              FROM domain_tool_invocations invocation
              JOIN agent_run_bindings binding ON binding.run_id=invocation.run_id
         LEFT JOIN \"{schema}\".agent_entries entry
                ON entry.session_id=binding.session_id
               AND entry.id=invocation.tool_batch_id
         LEFT JOIN domain_tool_jobs job ON job.invocation_id=invocation.invocation_id
         LEFT JOIN domain_tool_receipts receipt
                ON receipt.invocation_id=invocation.invocation_id
             WHERE {' AND '.join(predicates)}
          ORDER BY entry.seq NULLS LAST,invocation.tool_batch_index,
                   invocation.invocation_id""",
        tuple(params),
    )
    seen: set[str] = set()
    for row in rows:
        invocation_id = str(row.get("invocation_id") or "")
        batch_index = row.get("tool_batch_index")
        batch_size = row.get("tool_batch_size")
        if (
            not invocation_id
            or invocation_id in seen
            or row.get("causal_entry_seq") is None
            or row.get("causal_entry_type") != "message"
            or not isinstance(batch_size, int)
            or isinstance(batch_size, bool)
            or batch_size < 1
            or not isinstance(batch_index, int)
            or isinstance(batch_index, bool)
            or batch_index < 0
            or batch_index >= batch_size
        ):
            raise AgentToolCausalOrderError("agent_tool_causal_order_invalid")
        seen.add(invocation_id)
    return rows
