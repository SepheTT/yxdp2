from __future__ import annotations

from typing import Any
from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES
from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS


TOOL_RUNTIME_TOOLS_SCHEMA_VERSION = "tool_runtime_tools_v1"
SUPPORTED_TOOL_RUNTIME_HOST_TOOLS = (frozenset({"search_skill_kb", "read_skill_kb_section", "read_case_context"})
    | PATIENT_RECORD_TOOL_NAMES | REFERENCE_DATA_TOOLS)

# Server-owned tools that a package or version may never self-declare. They are
# assembled by the host from the exact version's managed external operation
# binding, so naming them here is a hard rejection rather than a silent drop:
# a manifest asking for external write access must fail loudly.
SERVER_OWNED_TOOL_RUNTIME_TOOLS = frozenset({"read_external_data", "write_external_data"})


def normalize_tool_runtime_tools(
    raw: Any,
    *,
    runtime_mode: str,
    execution_protocol: str,
    input_schema: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Normalize the server-owned host-tool declaration for tool_runtime_v1.

    The caller may declare tool names only. Realm, access, and handlers are
    server-defined; object-shaped entries are rejected so a manifest cannot
    smuggle host_process or write access into the runtime.
    """

    if raw is None:
        return None

    if isinstance(raw, dict):
        if "enabled_tools" in raw:
            raw_items = raw.get("enabled_tools")
        elif "tools" in raw:
            raw_items = raw.get("tools")
        else:
            raw_items = []
    else:
        raw_items = raw

    if not raw_items:
        return None
    if not isinstance(raw_items, list):
        raise ValueError("tool_runtime_tools must be a list of tool names")

    enabled_tools: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, str):
            raise ValueError("tool_runtime_tools entries must be string tool names")
        name = item.strip()
        if not name:
            continue
        if name in SERVER_OWNED_TOOL_RUNTIME_TOOLS:
            raise ValueError(f"server_owned_tool_runtime_tool:{name}")
        if name not in SUPPORTED_TOOL_RUNTIME_HOST_TOOLS:
            raise ValueError(f"unsupported_tool_runtime_tool:{name}")
        if name not in seen:
            seen.add(name)
            enabled_tools.append(name)

    if input_schema is not None and set(enabled_tools) & PATIENT_RECORD_TOOL_NAMES:
        if not any(f.get("type") == "encounter" for f in input_schema.get("fields", []) if isinstance(f, dict)):
            raise ValueError("patient_record_tools_require_encounter_input")

    if not enabled_tools:
        return None

    if runtime_mode != "deep_agent" or execution_protocol != "tool_runtime_v1":
        raise ValueError("tool_runtime_tools_requires_tool_runtime_v1")

    return {
        "schema_version": TOOL_RUNTIME_TOOLS_SCHEMA_VERSION,
        "enabled_tools": enabled_tools,
    }


def load_tool_runtime_tools(raw_json: Any) -> dict[str, Any] | None:
    """Load an already-normalized DB value defensively."""

    if isinstance(raw_json, dict):
        payload = raw_json
    else:
        import json

        try:
            payload = json.loads(raw_json or "null")
        except (TypeError, ValueError):
            return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schema_version") != TOOL_RUNTIME_TOOLS_SCHEMA_VERSION:
        return None
    enabled = payload.get("enabled_tools")
    if not isinstance(enabled, list):
        return None
    normalized = [
        item
        for item in (str(value or "").strip() for value in enabled)
        if item in SUPPORTED_TOOL_RUNTIME_HOST_TOOLS and item not in SERVER_OWNED_TOOL_RUNTIME_TOOLS
    ]
    if not normalized:
        return None
    return {
        "schema_version": TOOL_RUNTIME_TOOLS_SCHEMA_VERSION,
        "enabled_tools": list(dict.fromkeys(normalized)),
    }
