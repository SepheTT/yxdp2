"""Python-owned ToolSpecs for the hidden ``default_agent_v1`` profile.

The schemas are projected from the existing tool-runtime catalogs.  This file
only adds transport metadata (owner, timeout, replay and effect ceiling); it
does not duplicate tool executors or their authorization rules.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable

from app.core.config import get_settings
from app.services.deep_agent_tool_runtime_service import build_sandbox_tool_catalog
from app.services.tool_runtime.network_tools import build_network_tool_catalog
from app.services.tool_runtime.orchestration_tools import build_orchestration_tool_catalog
from app.services.tool_runtime.rich_artifact_tools import build_rich_artifact_tool_catalog
from app.services.tool_runtime.search_skill_kb_tool import SEARCH_SKILL_KB_SCHEMA
from app.services.tool_runtime.default_agent_kb_v2 import (
    DEFAULT_AGENT_KB_V2_FINALIZE_SCHEMA,
)
from app.services.tool_runtime.task_tools import build_task_tool_catalog


NODE_LOCAL_TOOLS = frozenset({"task_create", "task_update", "task_list", "task_get"})
# A process crash can happen after these tools changed a workspace/child run
# but before PostgreSQL received the terminal receipt.  The existing executors
# do not accept an invocation id as an idempotency key, so replay is unsafe.
NEVER_REPLAY_TOOLS = frozenset({"write_file", "create_rich_artifact", "execute_command", "run_skill"})
ARTIFACT_WRITE_TOOLS = frozenset({
    "write_file", "execute_command", "create_rich_artifact",
    "run_skill",
})


def _catalog_schemas(*, include_web_search: bool) -> list[dict[str, Any]]:
    catalogs = [
        build_task_tool_catalog(),
        build_sandbox_tool_catalog(),
        build_rich_artifact_tool_catalog(),
        build_orchestration_tool_catalog(),
        build_network_tool_catalog(web_search_enabled=include_web_search),
    ]
    schemas: list[dict[str, Any]] = [
        SEARCH_SKILL_KB_SCHEMA,
        DEFAULT_AGENT_KB_V2_FINALIZE_SCHEMA,
    ]
    for catalog in catalogs:
        schemas.extend(builder.schema for builder in catalog.values())
    return schemas


def _timeout_ms(name: str) -> int:
    settings = get_settings()
    if name == "run_skill":
        # The worker still clamps this against the immutable invocation
        # deadline and its own ARQ timeout.  V1's contract ceiling is 30 min;
        # the existing two-hour general-run janitor is a recovery backstop, not
        # an interactive tool deadline.
        return 1_800_000
    if name in {"read_file", "write_file", "list_files", "execute_command", "create_rich_artifact"}:
        return min(1_800_000, max(1_000, int(settings.sandbox_timeout_seconds) * 1_000))
    return 30_000


def _max_effect(name: str) -> str:
    if name in ARTIFACT_WRITE_TOOLS:
        return "artifact_write"
    if name in {"task_create", "task_update"}:
        return "draft_write"
    return "read"


def _descriptor(schema: dict[str, Any]) -> dict[str, Any]:
    function = schema.get("function") if isinstance(schema, dict) else None
    if not isinstance(function, dict):
        raise ValueError("agent_default_tool_schema_invalid")
    name = str(function.get("name") or "").strip()
    description = str(function.get("description") or "").strip()
    parameters = function.get("parameters")
    if not name or not description or not isinstance(parameters, dict):
        raise ValueError("agent_default_tool_schema_invalid")
    owner = "node" if name in NODE_LOCAL_TOOLS else "python"
    return {
        "name": name,
        "label": name.replace("_", " "),
        "description": description,
        "parameters": deepcopy(parameters),
        "owner": owner,
        "execution_mode": "immediate" if owner == "node" else "async_job",
        "timeout_ms": _timeout_ms(name),
        "replay_policy": "never" if name in NEVER_REPLAY_TOOLS else "safe",
        "max_effect": _max_effect(name),
    }


def get_default_agent_tool_specs(*, include_web_search: bool | None = None) -> list[dict[str, Any]]:
    """Return the stable, sorted execution-profile ToolSpec projection."""

    enabled = bool(getattr(get_settings(), "tool_runtime_network_tools_enabled", False))
    include_search = enabled if include_web_search is None else bool(include_web_search)
    values = [_descriptor(schema) for schema in _catalog_schemas(include_web_search=include_search)]
    names = [item["name"] for item in values]
    if len(names) != len(set(names)):
        raise ValueError("agent_default_tool_schema_duplicate")
    return sorted(values, key=lambda item: item["name"])


def python_owned_default_agent_tool_names(specs: Iterable[dict[str, Any]] | None = None) -> frozenset[str]:
    values = list(specs) if specs is not None else get_default_agent_tool_specs()
    return frozenset(str(item["name"]) for item in values if item.get("owner") == "python")
