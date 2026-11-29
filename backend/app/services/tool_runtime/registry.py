from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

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
    HOST_EXTERNAL_OPERATION = "host_external_operation"
    RUN_STATE = "run_state"


class BudgetClass(str, Enum):
    WORK = "work"
    TASK = "task"
    DISCOVERY = "discovery"
    CHILD_SKILL = "child_skill"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    realm: Realm
    access: str
    side_effect: bool
    mints_evidence: bool
    required_context: tuple[str, ...] = ()
    required_role: str | None = None
    budget_class_override: BudgetClass | None = None


@dataclass(frozen=True)
class ToolDispatchResult:
    payload: dict
    blocked_after_bootstrap: bool = False


ToolExecutor = Callable[[dict], ToolDispatchResult]
RedactArgs = Callable[[dict], dict]
RedactResult = Callable[[dict], dict]
DisplayProjection = Callable[[dict, Optional[dict]], dict]


_RUN_STATE_TOOL_RULES = {
    "task_list": ("read", False, False),
    "task_get": ("read", False, False),
    "task_create": ("write", True, False),
    "task_update": ("write", True, False),
}

_HOST_ORCHESTRATION_TOOL_RULES = {
    "list_skills": ("read", False, False),
    "request_skill_selection": ("read", False, False),
    "run_skill": ("write", True, False),
}

_HOST_NETWORK_TOOL_RULES = {
    "web_fetch": ("read", False, False),
    "web_search": ("read", False, False),
}

# The two server-owned managed external operation tools. They are not part of
# any default tool set: they exist only when the exact skill version carries a
# usable `skill_config_json.external_operations` binding.
_HOST_EXTERNAL_OPERATION_TOOL_RULES = {
    "read_external_data": ("read", False, False),
    "write_external_data": ("write", True, False),
}

_ROLE_RANK = {"viewer": 0, "member": 1, "admin": 2}


def _native_path_guarded(spec: ToolSpec) -> bool:
    """Native side-effect tools whose execution commits the decision path."""
    return spec.side_effect and spec.realm is not Realm.RUN_STATE and spec.name != "run_skill"


def _execution_path_guarded(spec: ToolSpec) -> bool:
    """Tools that presuppose an execution path but can never resolve one.

    ``RUN_STATE`` writes persist task records, and every sandbox tool — reads
    included — boots a sandbox session through ``require_session``. Both are
    observable work performed on behalf of a capability decision that has not
    happened yet, so they stay closed until the turn actually resolves a path.
    Delivered discovery alone does not open them: it only shows the model the
    candidates, while the user may still have to choose. They deliberately do
    not call ``commit_native_path()`` either — creating a task or listing files
    is not a declaration that the turn will run natively, so the
    capability-decision retry and host-recovery fallbacks stay reachable.
    """
    if _native_path_guarded(spec):
        return False
    if spec.realm is Realm.RUN_STATE:
        return spec.side_effect
    return spec.realm is Realm.SANDBOX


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


def _host_external_operation_tool_allowed(
    spec: ToolSpec,
    *,
    dispatch_ctx: SandboxDispatchContext,
) -> bool:
    """Scoped authority for the two managed external operation tools.

    Visibility is derived from the exact skill version's resolved bindings that
    the host itself put on the dispatch context. A package manifest, the
    Default Agent substrate or a code-block runtime can never satisfy this.
    """

    rule = _HOST_EXTERNAL_OPERATION_TOOL_RULES.get(spec.name)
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
    if str(version_meta.get("skill_id") or "").strip() == DEFAULT_AGENT_SKILL_ID:
        return False
    if str(version_meta.get("runtime_adapter") or "").strip() == DEFAULT_AGENT_RUNTIME_ADAPTER:
        return False
    if str(version_meta.get("execution_protocol") or "").strip() != "tool_runtime_v1":
        return False
    if dispatch_ctx.host_conn is None:
        return False
    grouped = getattr(dispatch_ctx, "external_operation_bindings", None)
    if not isinstance(grouped, dict):
        return False
    effect = "read" if spec.access == "read" else "write"
    return bool(grouped.get(effect))


@dataclass(frozen=True)
class ToolBuilder:
    """Runtime tool catalog entry.

    Tool-specific observability belongs here rather than in the runner. Tools
    with long or sensitive args/results should declare redact_args and/or
    redact_result so general_run_events and trace previews do not persist raw
    content. display_projection is the product-facing progress text hook.
    """

    schema: dict
    build_executor: Callable[[RunToolContext, SandboxDispatchContext], ToolExecutor]
    redact_args: RedactArgs | None = None
    redact_result: RedactResult | None = None
    display_projection: DisplayProjection | None = None


@dataclass
class RuntimeToolSet:
    schemas: list[dict]
    executors: dict[str, ToolExecutor]
    redact_args_table: dict[str, RedactArgs] = field(default_factory=dict)
    redact_result_table: dict[str, RedactResult] = field(default_factory=dict)
    display_table: dict[str, DisplayProjection] = field(default_factory=dict)
    budget_class_table: dict[str, BudgetClass] = field(default_factory=dict)
    spec_table: dict[str, ToolSpec] = field(default_factory=dict)
    dispatch_context: SandboxDispatchContext | None = None
    discovery_only: bool = False

    def dispatch(self, name: str, args: dict) -> ToolDispatchResult:
        from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS
        if self.discovery_only and name not in DISCOVERY_TOOLS:
            return ToolDispatchResult({'ok': False, 'code': 'material_prepare_tool_forbidden',
                                       'error': '材料准备阶段只能查找和选择技能。'})
        decision = (
            self.dispatch_context.capability_decision_state
            if self.dispatch_context is not None
            else None
        )
        if decision is not None and decision.enabled and decision.terminal:
            return ToolDispatchResult(decision.terminal_payload())
        if (
            decision is not None and decision.enabled and decision.native_path_user_selected
            and name in {"list_skills", "request_skill_selection", "run_skill"}
        ):
            return ToolDispatchResult(decision.capability_declined_payload())
        executor = self.executors.get(name)
        if executor is None:
            return ToolDispatchResult({"ok": False, "error": f"未知工具: {name}"})
        spec = self.spec_table.get(name)
        if decision is not None and decision.enabled and spec is not None:
            if _native_path_guarded(spec):
                target_blocked = decision.requested_target_guard_payload()
                if target_blocked is not None:
                    return ToolDispatchResult(target_blocked)
                blocked = decision.native_path_guard_payload()
                if blocked is not None:
                    return ToolDispatchResult(blocked)
                decision.commit_native_path()
            elif _execution_path_guarded(spec):
                blocked = decision.execution_path_guard_payload()
                if blocked is not None:
                    return ToolDispatchResult(blocked)
        return executor(args)

    def observability_args(self, name: str, args: dict) -> dict:
        hook = self.redact_args_table.get(name)
        return hook(args) if hook else args

    def result_trace_preview(self, name: str, payload: dict) -> dict | None:
        hook = self.redact_result_table.get(name)
        return hook(payload) if hook else None

    def display(self, name: str, args: dict, payload: dict | None = None) -> dict | None:
        hook = self.display_table.get(name)
        return hook(args, payload) if hook else None

    def budget_class(self, name: str) -> BudgetClass:
        return self.budget_class_table.get(name, BudgetClass.UNKNOWN)


def derive_budget_class(spec: ToolSpec) -> BudgetClass:
    if spec.budget_class_override is not None:
        return spec.budget_class_override
    if spec.realm is Realm.RUN_STATE:
        return BudgetClass.TASK
    if spec.realm is Realm.HOST_ORCHESTRATION:
        if spec.name in {"list_skills", "request_skill_selection"}:
            return BudgetClass.DISCOVERY
        if spec.name == "run_skill":
            return BudgetClass.CHILD_SKILL
    return BudgetClass.WORK


def build_runtime_tool_set(
    specs: list[ToolSpec],
    catalog: dict[str, ToolBuilder],
    *,
    run_ctx: RunToolContext,
    dispatch_ctx: SandboxDispatchContext,
) -> RuntimeToolSet:
    from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS, discovery_only
    prepare = discovery_only(run_ctx.audit_source_context)
    from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES, authorized_spec
    from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS
    schemas: list[dict] = []
    executors: dict[str, ToolExecutor] = {}
    redact_args_table: dict[str, RedactArgs] = {}
    redact_result_table: dict[str, RedactResult] = {}
    display_table: dict[str, DisplayProjection] = {}
    budget_class_table: dict[str, BudgetClass] = {}
    spec_table: dict[str, ToolSpec] = {}
    material_runtime = getattr(dispatch_ctx, 'workspace_material_runtime', None)
    for spec in specs:
        if prepare and spec.name not in DISCOVERY_TOOLS:
            continue
        if spec.name in PATIENT_RECORD_TOOL_NAMES:
            if not run_ctx.encounter_context:
                continue
            if not authorized_spec(spec,run_ctx,dispatch_ctx):
                raise ValueError(f"realm/access not allowed for patient record tool: {spec.name}")
        # Viewers may inspect read-only capability facts, but mutating tools are
        # absent from the advertised schema and remain unavailable to dispatch.
        # This check intentionally precedes per-tool context/role validation so
        # an excluded mutation cannot make a viewer's read-only catalog fail.
        if run_ctx.effective_role == "viewer" and spec.side_effect:
            continue
        for field in spec.required_context:
            if not run_ctx.supports_field(field) or not run_ctx.has_context_value(field):
                raise ValueError(f"missing required context for {spec.name}: {field}")
        if spec.required_role is not None:
            role_ok = _ROLE_RANK.get(run_ctx.effective_role, -1) >= _ROLE_RANK.get(spec.required_role, 99)
            if not role_ok:
                raise ValueError(f"required role for {spec.name} not satisfied: {spec.required_role}")
        if spec.realm is Realm.SANDBOX:
            pass
        elif (material_runtime is not None and material_runtime.run_id == run_ctx.run_id
              and spec.realm is Realm.HOST_CONTEXT and not spec.side_effect
              and material_runtime.tools.get(spec.name, (None,))[0] is spec):
            pass
        elif spec.realm is Realm.HOST_DB and spec.access == "read" and spec.name in {"search_skill_kb", "read_skill_kb_section"}:
            pass
        elif (spec.realm is Realm.HOST_CONTEXT and spec.access == "read" and spec.name == "read_uploaded_file"
              and not spec.side_effect and not spec.mints_evidence
              and dispatch_ctx.host_conn is not None and getattr(dispatch_ctx, "runtime_files", None)):
            pass
        elif spec.realm is Realm.HOST_CONTEXT and spec.access == "read" and spec.name == "read_case_context":
            pass
        elif (spec.realm is Realm.HOST_CONTEXT and spec.access == "read" and spec.name in (*REFERENCE_DATA_TOOLS, "read_skill_rules")
              and not spec.side_effect and dispatch_ctx.knowledge_receipt_registry is not None):
            pass
        elif (spec.realm is Realm.HOST_CONTEXT and spec.access == 'write'
              and spec.name == 'submit_decision_inputs' and not spec.side_effect and not spec.mints_evidence
              and getattr(dispatch_ctx, 'decision_session', None) is not None):
            from app.services.decision_rules_lifecycle import declaration
            if declaration(dispatch_ctx.version_meta) is None or dispatch_ctx.decision_session.run_id != run_ctx.run_id:
                raise ValueError('decision_run_binding_required')
        elif (spec.realm is Realm.HOST_CONTEXT and spec.access == 'write'
              and spec.name == 'append_table_rows' and not spec.side_effect and not spec.mints_evidence
              and getattr(dispatch_ctx, 'table_row_accumulator', None) is not None):
            from app.services.structured_table_result_service import table_contract
            from app.services.check_items_contract import declaration as items_declaration
            if not table_contract(dispatch_ctx.version_meta) and items_declaration(dispatch_ctx.version_meta) is None:
                raise ValueError('table_result_contract_required')
        elif spec.name in PATIENT_RECORD_TOOL_NAMES and authorized_spec(spec,run_ctx,dispatch_ctx):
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
        elif spec.realm is Realm.HOST_EXTERNAL_OPERATION and _host_external_operation_tool_allowed(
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
        spec_table[spec.name] = spec
        budget_class_table[spec.name] = derive_budget_class(spec)
        if builder.redact_args is not None:
            redact_args_table[spec.name] = builder.redact_args
        if builder.redact_result is not None:
            redact_result_table[spec.name] = builder.redact_result
        if builder.display_projection is not None:
            display_table[spec.name] = builder.display_projection
    return RuntimeToolSet(
        schemas=schemas,
        executors=executors,
        redact_args_table=redact_args_table,
        redact_result_table=redact_result_table,
        display_table=display_table,
        budget_class_table=budget_class_table,
        spec_table=spec_table,
        dispatch_context=dispatch_ctx,
        discovery_only=prepare,
    )
