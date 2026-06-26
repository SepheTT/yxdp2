from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class Realm(str, Enum):
    SANDBOX = "sandbox"
    HOST_DB = "host_db"
    HOST_CONTEXT = "host_context"
    HOST_PROCESS = "host_process"
    HOST_ORCHESTRATION = "host_orchestration"
    HOST_NETWORK = "host_network"
    RUN_STATE = "run_state"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    realm: Realm
    access: str
    side_effect: bool
    mints_evidence: bool
    required_context: tuple[str, ...] = ()
    required_role: str | None = None


@dataclass(frozen=True)
class ToolDispatchResult:
    payload: dict
    blocked_after_bootstrap: bool = False


ToolExecutor = Callable[[dict], ToolDispatchResult]


_RUN_STATE_TOOL_RULES = {
    "task_list": ("read", False, False),
    "task_get": ("read", False, False),
    "task_create": ("write", True, False),
    "task_update": ("write", True, False),
}

_HOST_ORCHESTRATION_TOOL_RULES = {
    "list_skills": ("read", False, False),
    "run_skill": ("write", True, False),
}

_HOST_NETWORK_TOOL_RULES = {
    "web_fetch": ("read", False, False),
    "web_search": ("read", False, False),
}


def _run_state_tool_allowed(spec: ToolSpec) -> bool:
    rule = _RUN_STATE_TOOL_RULES.get(spec.name)
    if rule is None:
        return False
    access, side_effect, mints_evidence = rule
    return (
        spec.access == access
        and spec.side_effect is side_effect
        and spec.mints_evidence is mints_evidence
    )


def _host_orchestration_tool_allowed(
    spec: ToolSpec,
    *,
    run_ctx: RunToolContext,
    dispatch_ctx: SandboxDispatchContext,
) -> bool:
    rule = _HOST_ORCHESTRATION_TOOL_RULES.get(spec.name)
    if rule is None:
        return False
    access, side_effect, mints_evidence = rule
    if (
        spec.access != access
        or spec.side_effect is not side_effect
        or spec.mints_evidence is not mints_evidence
    ):
        return False
    version_meta = dispatch_ctx.version_meta if isinstance(dispatch_ctx.version_meta, dict) else {}
    if str(version_meta.get("skill_id") or "").strip() != DEFAULT_AGENT_SKILL_ID:
        return False
    if str(version_meta.get("runtime_adapter") or "").strip() != DEFAULT_AGENT_RUNTIME_ADAPTER:
        return False
    if not str(run_ctx.user_id or "").strip():
        return False
    if dispatch_ctx.host_conn is None:
        return False
    return True


def _host_network_tool_allowed(
    spec: ToolSpec,
    *,
    dispatch_ctx: SandboxDispatchContext,
) -> bool:
    rule = _HOST_NETWORK_TOOL_RULES.get(spec.name)
    if rule is None:
        return False
    access, side_effect, mints_evidence = rule
    if (
        spec.access != access
        or spec.side_effect is not side_effect
        or spec.mints_evidence is not mints_evidence
    ):
        return False
    return bool(getattr(dispatch_ctx, "network_tools_enabled", False))


@dataclass(frozen=True)
class ToolBuilder:
    schema: dict
    build_executor: Callable[[RunToolContext, SandboxDispatchContext], ToolExecutor]


@dataclass
class RuntimeToolSet:
    schemas: list[dict]
    executors: dict[str, ToolExecutor]

    def dispatch(self, name: str, args: dict) -> ToolDispatchResult:
        executor = self.executors.get(name)
        if executor is None:
            return ToolDispatchResult({"ok": False, "error": f"未知工具: {name}"})
        return executor(args)


def build_runtime_tool_set(
    specs: list[ToolSpec],
    catalog: dict[str, ToolBuilder],
    *,
    run_ctx: RunToolContext,
    dispatch_ctx: SandboxDispatchContext,
) -> RuntimeToolSet:
    schemas: list[dict] = []
    executors: dict[str, ToolExecutor] = {}
    for spec in specs:
        for field in spec.required_context:
            if not run_ctx.supports_field(field) or not run_ctx.has_context_value(field):
                raise ValueError(f"missing required context for {spec.name}: {field}")
        if spec.required_role is not None:
            if spec.required_role == "admin":
                role_ok = run_ctx.is_admin
            else:
                role_ok = False
            if not role_ok:
                raise ValueError(f"required role for {spec.name} not satisfied: {spec.required_role}")
        if spec.realm is Realm.SANDBOX:
            pass
        elif spec.realm is Realm.HOST_DB and spec.access == "read" and spec.name == "search_skill_kb":
            pass
        elif spec.realm is Realm.HOST_CONTEXT and spec.access == "read" and spec.name == "read_case_context":
            pass
        elif spec.realm is Realm.RUN_STATE and _run_state_tool_allowed(spec):
            pass
        elif spec.realm is Realm.HOST_ORCHESTRATION and _host_orchestration_tool_allowed(
            spec,
            run_ctx=run_ctx,
            dispatch_ctx=dispatch_ctx,
        ):
            pass
        elif spec.realm is Realm.HOST_NETWORK and _host_network_tool_allowed(
            spec,
            dispatch_ctx=dispatch_ctx,
        ):
            pass
        else:
            raise ValueError(f"realm/access not allowed for tool_runtime: {spec.realm}/{spec.access}/{spec.name}")
        builder = catalog.get(spec.name)
        if builder is None:
            raise ValueError(f"missing tool builder for {spec.name}")
        schemas.append(builder.schema)
        executors[spec.name] = builder.build_executor(run_ctx, dispatch_ctx)
    return RuntimeToolSet(schemas=schemas, executors=executors)
