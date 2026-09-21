"""Frozen source-read ownership and Host-only cumulative budget capture.

Claimed is potentially executed, not proof of I/O. Unknown consumption must
never grant another worker a free replay. No source text lives in this carrier.
"""
from contextvars import ContextVar
from datetime import datetime, timezone
from app.services.agent_runtime_contracts import canonical_sha256

KEY = "source_read_lifecycle_policy"
VERSION = "source-read-lifecycle/v1"
UNKNOWN = "agent_source_read_consumption_unknown"
CURRENT = ContextVar("source_read_consumption", default=None)


def selected(frozen):
    value = frozen.get(KEY)
    if value is not None and value != VERSION:
        raise ValueError("source_read_lifecycle_policy_invalid")
    return value == VERSION


def protected(row):
    return (selected(row.get("frozen_target_json") or {})
            and row.get("tool_name") == "document_source_quote"
            and ((row.get("args_json") or {}).get("action") in {"query", "find", "read"}
                 or ((row.get("args_json") or {}).get("action") == "explain"
                     and "table_filter" in (row.get("args_json") or {}))))


def identity(row):
    started = row.get("started_at")
    if isinstance(started, datetime):
        started = started.astimezone(timezone.utc).isoformat()
    return {**{k: str(row.get(k) or "") for k in
               ("run_id", "attempt_id", "invocation_id")},
            "started_at": str(started or ""),
            "args_hash": canonical_sha256(row.get("args_json") or {}),
            "frozen_hash": canonical_sha256(row.get("frozen_target_json") or {})}


class Consumption:
    """In-process capability created by the executor, never by tool payloads."""
    def __init__(self, row, worker_id):
        self.identity = identity(row)
        self.worker_id = worker_id
        self.root = None
        self.children = []
        self.prior = None
        self.complete = False

    def bind_budget(self, budget):
        self.root = budget
        self.prior = {"action_count": budget.action_count, "consumed_bytes": budget.consumed_bytes}
        self.children = []
        self.complete = False

    def matches(self, row, worker_id=None):
        return (self.identity == identity(row)
                and (worker_id is None or self.worker_id == worker_id))

    def snapshot(self):
        known = None if self.root is None else {
            "action_count": self.root.action_count,
            "consumed_bytes": self.root.consumed_bytes + sum(b.consumed_bytes for b in self.children)}
        return {"schema_version": VERSION, "execution": self.identity,
                "worker_id": self.worker_id,
                "status": "known" if self.complete or (known is not None and known == self.prior) else "partial_unknown" if known else "unknown",
                "cumulative": known, "prior": self.prior,
                "delta": None if known is None else {k: known[k] - self.prior[k] for k in known}}


def carrier(row):
    value = row.get("_host_source_read_tracker")
    return value if isinstance(value, Consumption) and value.matches(row) else None


def bind_budget(budget):
    value = CURRENT.get()
    if value is not None:
        value.bind_budget(budget)


def scoped_budget(budget):
    value = CURRENT.get()
    if value is not None and value.root is not None:
        value.children.append(budget)
    return budget


def merged(budget):
    value = CURRENT.get()
    if value is not None:
        value.children = [b for b in value.children if b is not budget]


def read_complete():
    value = CURRENT.get()
    if value is not None:
        value.complete = True
