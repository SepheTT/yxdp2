"""Canonical, database-independent policy metadata for ``default_agent_v1``."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from app.services.agent_runtime_contracts import (
    CONTRACT_ROOT,
    canonical_sha256,
    default_agent_system_prompt_sha256,
)
from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
    DEFAULT_AGENT_SKILL_NAME,
    DEFAULT_AGENT_VERSION_ID,
)
from app.services.execution_budget import TOOL_RUNTIME_DEFAULT_MAX_STEPS


DEFAULT_AGENT_POLICY: dict[str, Any] = {
    "task_tools_enabled": True,
    "orchestration_tools_enabled": True,
    "web_tools_enabled": True,
    "network_enabled": False,
    "allow_code_execution": True,
    "sandbox_image": "skill-runtime:latest",
    "max_steps": TOOL_RUNTIME_DEFAULT_MAX_STEPS,
    "max_child_skill_runs_per_parent": 2,
}

DEFAULT_AGENT_TOOL_RUNTIME_TOOLS: dict[str, Any] = {
    "schema_version": "tool_runtime_tools_v1",
    "enabled_tools": ["search_skill_kb"],
}
DEFAULT_AGENT_METHOD_VERSION = "pi-default-agent.v1"


class AgentDefaultPolicyError(ValueError):
    pass


def default_agent_asset_root() -> Path:
    root = CONTRACT_ROOT / "default-agent-assets"
    prompt = root / "system-prompt.md"
    spreadsheet = root / "scripts" / "spreadsheet_profile.py"
    if not root.is_dir() or not prompt.is_file() or not spreadsheet.is_file():
        raise AgentDefaultPolicyError("agent_default_policy_asset_missing")
    default_agent_system_prompt_sha256()
    return root.resolve()


def _compile_hash(tool_specs: list[dict[str, Any]]) -> str:
    return canonical_sha256({
        "method_version": DEFAULT_AGENT_METHOD_VERSION,
        "prompt_sha256": default_agent_system_prompt_sha256(),
        "policy": DEFAULT_AGENT_POLICY,
        "tool_runtime_tools": DEFAULT_AGENT_TOOL_RUNTIME_TOOLS,
        "tool_specs": tool_specs,
    })


def synthetic_default_agent_version_metadata(
    *,
    tool_specs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if tool_specs is None:
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs

        tool_specs = get_default_agent_tool_specs()
    values = [deepcopy(item) for item in tool_specs]
    return {
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "skill_version_id": DEFAULT_AGENT_VERSION_ID,
        "skill_name": DEFAULT_AGENT_SKILL_NAME,
        "applicable_review_type": "general_task",
        "capability_type": "default_agent_chat",
        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        "execution_profile": "general_flexible",
        "runtime_mode": "deep_agent",
        "execution_protocol": "tool_runtime_v1",
        "agent_policy_json": deepcopy(DEFAULT_AGENT_POLICY),
        "tool_runtime_tools_json": deepcopy(DEFAULT_AGENT_TOOL_RUNTIME_TOOLS),
        "skill_config_json": {},
        "bundle_root_path": str(default_agent_asset_root()),
        "method_version": DEFAULT_AGENT_METHOD_VERSION,
        "method_compile_hash": _compile_hash(values),
    }


def validate_synthetic_default_agent_version_metadata(
    value: dict[str, Any],
    *,
    tool_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    expected = synthetic_default_agent_version_metadata(tool_specs=tool_specs)
    if value != expected:
        raise AgentDefaultPolicyError("agent_default_policy_identity_invalid")
    return deepcopy(expected)
