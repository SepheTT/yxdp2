from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class Realm(str, Enum):
    SANDBOX = "sandbox"
    HOST_DB = "host_db"
    HOST_PROCESS = "host_process"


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


@dataclass(frozen=True)
class ToolBuilder:
    schema: dict
    build_executor: Callable[[SandboxDispatchContext], ToolExecutor]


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
    del run_ctx  # Reserved for B1b+ context-aware builders.
    schemas: list[dict] = []
    executors: dict[str, ToolExecutor] = {}
    for spec in specs:
        if spec.realm is not Realm.SANDBOX:
            raise ValueError(f"realm {spec.realm} not allowed in tool_runtime first cut")
        builder = catalog.get(spec.name)
        if builder is None:
            raise ValueError(f"missing tool builder for {spec.name}")
        schemas.append(builder.schema)
        executors[spec.name] = builder.build_executor(dispatch_ctx)
    return RuntimeToolSet(schemas=schemas, executors=executors)

