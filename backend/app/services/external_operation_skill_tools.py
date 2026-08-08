"""The two fixed host tools a bound general Skill may see.

``read_external_data`` and ``write_external_data`` are server-owned. They are
assembled *only* from a Skill's exact-version
``skill_config_json.external_operations`` binding — never from a package's
self-reported ``tool_runtime_tools_json``, never from a skill_id lookup of the
latest configuration, and never for the Default Agent substrate,
``code_block_v1`` or clinical Methods.

Both ``default`` and ``deep_agent + tool_runtime_v1`` build their model-facing
schema here and dispatch through the same host validation into the same
``managed_external_operation_executor``.
"""

from __future__ import annotations

import json
from typing import Any

from app.services.managed_external_connection_service import (
    ManagedConnectionError,
    resolve_bindings_for_version,
)
from app.services.managed_external_operation_executor import (
    STUDIO_EVAL_RUN_PURPOSE,
    TEST_MODE_REAL,
    TEST_MODE_SAMPLE,
    SkillWriteInvocation,
    execute_external_operation,
)

READ_EXTERNAL_DATA_TOOL = "read_external_data"
WRITE_EXTERNAL_DATA_TOOL = "write_external_data"

# Stable code a run reports when a declared managed binding cannot be assembled.
# The same word the publish gate already uses, so one vocabulary covers "this
# Version may not be published" and "this Version may not run right now".
EXTERNAL_OPERATION_UNAVAILABLE = "external_operation_unavailable"

# Frozen tool names. Kept as a module constant so tool_authority can prove a
# package manifest never declares them.
EXTERNAL_OPERATION_TOOL_NAMES = frozenset({READ_EXTERNAL_DATA_TOOL, WRITE_EXTERNAL_DATA_TOOL})

_EFFECT_BY_TOOL = {READ_EXTERNAL_DATA_TOOL: "read", WRITE_EXTERNAL_DATA_TOOL: "write"}


def resolve_external_write_test_mode(runtime_options: Any, *, run_purpose: Any = None) -> str:
    """Resolve the Studio test option for real external writes.

    ``run_purpose`` is host-owned (it is what the run entry persisted into
    ``general_runs``), and only a saved-version ``studio_eval`` run may rehearse
    a write. A caller can therefore put ``external_write_test_mode=sample`` in
    its runtime options all it likes: a production run still executes for real.
    The executor re-checks the persisted purpose, so this is defence in depth
    rather than the only gate.

    Reads never have a sample mode — a read has no side effect, so faking it
    would only hide a broken contract.

    Inside a ``studio_eval`` run a missing or malformed option falls back to
    ``sample``, because the only way to reach this function without an explicit
    choice is a caller that never asked the user — an older client, a failed
    catalog load, a hand-made request. "The user did not choose" must not mean
    "write to the live system"; the confirmation dialog is what turns a test
    into a real write, so its absence has to mean the safe half.
    """

    if str(run_purpose or "").strip() != STUDIO_EVAL_RUN_PURPOSE:
        return TEST_MODE_REAL
    payload = runtime_options if isinstance(runtime_options, dict) else {}
    nested = payload.get("skill_run_context")
    if not payload.get("external_write_test_mode") and isinstance(nested, dict):
        payload = nested
    value = str(payload.get("external_write_test_mode") or "").strip().lower()
    return value if value in {TEST_MODE_SAMPLE, TEST_MODE_REAL} else TEST_MODE_SAMPLE


def version_external_operation_bindings(version: Any) -> list[dict[str, str]]:
    """Read the binding list off one exact skill version row or hydrated dict.

    Accepts both the raw DB row (``skill_config_json``) and the hydrated shape
    (``skill_config``). Anything malformed resolves to "no bindings" rather
    than raising, because a broken stored value must remove capability, not
    break the run. ``create_skill_version`` is the gate that keeps clinical
    Methods and code-block Skills from ever persisting a binding.
    """

    if not isinstance(version, dict):
        return []
    config: Any = version.get("skill_config")
    if not isinstance(config, dict):
        raw = version.get("skill_config_json")
        if isinstance(raw, dict):
            config = raw
        else:
            try:
                config = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
            except (TypeError, ValueError):
                config = {}
    if not isinstance(config, dict):
        return []
    from app.services.managed_external_connection_service import (
        ManagedConnectionError,
        normalize_external_operation_bindings,
    )

    try:
        return normalize_external_operation_bindings(config.get("external_operations"))
    except ManagedConnectionError:
        return []


def strip_untrusted_external_operations(skill_config: Any) -> dict[str, Any]:
    """Remove any external operation binding a package claimed for itself.

    A third-party bundle's ``source/skill_config.json`` is caller-supplied data,
    not an authorization. The frozen contract is explicit: after importing a
    Skill, only an author or admin binding operations in the platform and
    creating a new Version grants external reach. Import therefore lands with no
    binding at all, and the user's later explicit create-version keeps working
    unchanged.

    Returns a copy; the input is never mutated.
    """

    if not isinstance(skill_config, dict):
        return {}
    return {key: value for key, value in skill_config.items() if key != "external_operations"}


def external_operations_runtime_eligible(
    *,
    execution_profile: Any,
    runtime_mode: Any,
    execution_protocol: Any,
    skill_id: Any = "",
    runtime_adapter: Any = "",
) -> bool:
    """The one rule for which runtime family may hold external operations.

    Used by the create-version gate, by runtime tool assembly and by the publish
    gate. Runtime assembly must not simply trust that the create gate once ran:
    ``skill_config_json`` is also written by package import, blueprint creation,
    version cloning and bootstrap, so eligibility is re-derived from the live
    skill/version rows every time.
    """

    from app.services.default_agent_constants import (
        DEFAULT_AGENT_RUNTIME_ADAPTER,
        DEFAULT_AGENT_SKILL_ID,
    )

    if str(execution_profile or "") != "general_flexible":
        return False
    if str(skill_id or "").strip() == DEFAULT_AGENT_SKILL_ID:
        return False
    if str(runtime_adapter or "").strip() == DEFAULT_AGENT_RUNTIME_ADAPTER:
        return False
    mode = str(runtime_mode or "default")
    if mode == "default":
        return True
    if mode == "deep_agent":
        return str(execution_protocol or "") == "tool_runtime_v1"
    return False


def resolve_eligible_version_bindings(conn: Any, version: Any) -> list[dict[str, str]]:
    """Bindings this exact version is actually allowed to use at run time.

    Reads the binding off the version, then re-derives runtime eligibility from
    the live ``skills`` / ``skill_versions`` rows keyed on ``skill_version_id``.
    An ineligible version yields no bindings and therefore no tools — fail
    closed and silent, exactly like an unbound Skill.
    """

    bindings = version_external_operation_bindings(version)
    if not bindings:
        return []
    version_id = str((version or {}).get("skill_version_id") or "").strip()
    if not version_id or conn is None:
        return []
    from app.core.database import fetch_one

    row = fetch_one(
        conn,
        """
        SELECT s.execution_profile, s.skill_id,
               sv.runtime_mode, sv.execution_protocol, sv.runtime_adapter
          FROM skill_versions sv
          JOIN skills s ON s.skill_id = sv.skill_id
         WHERE sv.skill_version_id = %s
        """,
        (version_id,),
    )
    if not row:
        return []
    if not external_operations_runtime_eligible(
        execution_profile=row.get("execution_profile"),
        runtime_mode=row.get("runtime_mode"),
        execution_protocol=row.get("execution_protocol"),
        skill_id=row.get("skill_id"),
        runtime_adapter=row.get("runtime_adapter"),
    ):
        return []
    return bindings


def _field_line(item: dict[str, Any]) -> str:
    flag = "必填" if item.get("required") else "可选"
    return f"{item.get('field_key')}（{item.get('display_name')}，{item.get('type')}，{flag}）"


def _operation_help(entry: dict[str, Any]) -> str:
    operation = entry["operation"]
    request_fields = operation.get("request_fields") or []
    response_fields = operation.get("response_fields") or []
    request_text = "、".join(_field_line(item) for item in request_fields) or "无"
    response_text = "、".join(_field_line(item) for item in response_fields) or "无"
    return (
        f'- operation_id="{operation.get("operation_id")}"：'
        f'{entry["connection_display_name"]} > {operation.get("display_name")}\n'
        f"    输入字段：{request_text}\n"
        f"    返回字段：{response_text}"
    )


def _tool_schema(tool_name: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    operation_ids = [str(entry["operation"].get("operation_id")) for entry in entries]
    if tool_name == READ_EXTERNAL_DATA_TOOL:
        head = "读取信息中心已配置的外部系统数据。只能使用下列已授权操作："
    else:
        head = (
            "向信息中心已配置的外部系统写入数据。写入不会自动重试，"
            "同一次运行中同一个操作只会真实发送一次。只能使用下列已授权操作："
        )
    description = head + "\n" + "\n".join(_operation_help(entry) for entry in entries)
    return {
        "type": "function",
        "function": {
            "name": tool_name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "operation_id": {
                        "type": "string",
                        "description": "要调用的操作",
                        "enum": operation_ids,
                    },
                    "inputs": {
                        "type": "object",
                        "description": "该操作声明的业务字段；未声明的字段会被丢弃",
                    },
                },
                "required": ["operation_id", "inputs"],
            },
        },
    }


# The model only ever sends `operation_id`, so an operation_id that means two
# different systems inside one tool is unresolvable by construction.
AMBIGUOUS_OPERATION_ID_CODE = "external_operation_id_ambiguous"


def find_ambiguous_operation_ids(entries: Any) -> list[str]:
    """Operation ids that mean more than one connection inside a single tool.

    ``entries`` is an iterable of ``(effect, operation_id, connection_id)``.
    ``read_external_data`` and ``write_external_data`` are separate tools with
    separate enums, so the same id under different effects is fine; the same id
    under one effect is not, because the frozen tool signature is
    ``operation_id + inputs`` and no connection can be named.
    """

    seen: dict[tuple[str, str], set[str]] = {}
    for effect, operation_id, connection_id in entries:
        key = (str(effect or ""), str(operation_id or ""))
        seen.setdefault(key, set()).add(str(connection_id or ""))
    return sorted(
        f"{effect}:{operation_id}"
        for (effect, operation_id), connections in seen.items()
        if len(connections) > 1
    )


def resolve_skill_external_operations(
    conn: Any, bindings: list[dict[str, str]] | None
) -> dict[str, list[dict[str, Any]]]:
    """Group this exact version's bindings by effect — all of them or none.

    A Version that declares managed external operations is a Version that
    *needs* them. Dropping the unusable ones used to leave the model with a
    partial toolset, or with none at all, and the run continued: an M6 run
    against an unchecked connection finished ``success`` with a ticket number
    the model had invented, because "no tool" is indistinguishable from "the
    model chose not to call it". A warning is not a gate.

    So the contract is all-or-nothing, and it is enforced *here*, in the one
    owner both runtimes assemble through, before any model call: if a declared
    binding is missing, inactive, unchecked, or its effect is ambiguous across
    connections, this raises ``external_operation_unavailable`` and the run
    fails closed with no business output and no outbound request.

    An unbound Version is untouched — it declares nothing, so it needs nothing.
    """

    if not bindings:
        return {"read": [], "write": []}
    declared = [dict(item) for item in bindings]
    resolved = resolve_bindings_for_version(conn, list(declared), require_ready=True)

    # Every declared binding must have come back. `resolve_bindings_for_version`
    # drops what it cannot resolve, which is the right shape for a projection
    # and the wrong shape for capability assembly.
    resolved_keys = {
        (str(entry.get("connection_id") or ""), str((entry.get("operation") or {}).get("operation_id") or ""))
        for entry in resolved
    }
    missing = [
        f"{str(item.get('connection_id') or '')}/{str(item.get('operation_id') or '')}"
        for item in declared
        if (str(item.get("connection_id") or ""), str(item.get("operation_id") or "")) not in resolved_keys
    ]
    if missing:
        raise ManagedConnectionError(
            EXTERNAL_OPERATION_UNAVAILABLE,
            f"{EXTERNAL_OPERATION_UNAVAILABLE}:binding_unavailable:{','.join(sorted(missing))}",
        )

    grouped: dict[str, list[dict[str, Any]]] = {"read": [], "write": []}
    for entry in resolved:
        effect = str(entry["operation"].get("effect") or "")
        if effect in grouped:
            grouped[effect].append(entry)
    ambiguous = find_ambiguous_operation_ids(
        (effect, entry["operation"].get("operation_id"), entry["connection_id"])
        for effect, items in grouped.items()
        for entry in items
    )
    if ambiguous:
        # Same reason the tool used to disappear: picking one side would choose
        # a target system on the model's behalf. Now it stops the run instead.
        raise ManagedConnectionError(
            EXTERNAL_OPERATION_UNAVAILABLE,
            f"{EXTERNAL_OPERATION_UNAVAILABLE}:effect_ambiguous:{','.join(sorted(ambiguous))}",
        )
    return grouped


def build_external_operation_tool_schemas(
    grouped: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    if grouped.get("read"):
        schemas.append(_tool_schema(READ_EXTERNAL_DATA_TOOL, grouped["read"]))
    if grouped.get("write"):
        schemas.append(_tool_schema(WRITE_EXTERNAL_DATA_TOOL, grouped["write"]))
    return schemas


def dispatch_external_operation_tool(
    *,
    tool_name: str,
    args: Any,
    grouped: dict[str, list[dict[str, Any]]],
    run_id: str | None,
    write_test_mode: str = TEST_MODE_REAL,
) -> dict[str, Any]:
    """Host-side dispatch. Re-checks the binding even if the model bypasses schema."""

    effect = _EFFECT_BY_TOOL.get(tool_name)
    if effect is None:
        return {
            "status": "failed",
            "error_code": "operation_not_found",
            "message": f"unknown external tool: {tool_name}",
        }
    payload = args if isinstance(args, dict) else {}
    operation_id = str(payload.get("operation_id") or "").strip()
    allowed = {
        str(entry["operation"].get("operation_id")): entry for entry in grouped.get(effect) or []
    }
    entry = allowed.get(operation_id)
    if entry is None:
        # Not bound to this exact version, or bound with the other effect.
        return {
            "status": "failed",
            "connection_id": "",
            "operation_id": operation_id,
            "effect": effect,
            "data": {},
            "error_code": "operation_not_found",
            "message": "该操作未授权给当前能力版本",
            "duration_ms": 0,
        }

    if effect == "write":
        invocation = SkillWriteInvocation(run_id=str(run_id or ""))
        test_mode = write_test_mode if write_test_mode in {TEST_MODE_SAMPLE, TEST_MODE_REAL} else TEST_MODE_REAL
    else:
        invocation = None
        test_mode = TEST_MODE_REAL
    result = execute_external_operation(
        connection_id=str(entry["connection_id"]),
        operation_id=operation_id,
        effect=effect,
        inputs=payload.get("inputs"),
        invocation=invocation,
        test_mode=test_mode,
    )
    return result.to_dict()


def build_default_mode_external_tools(
    conn: Any,
    bindings: list[dict[str, str]] | None,
    *,
    write_test_mode: str = TEST_MODE_REAL,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """default-mode assembly: (tool schemas, executors keyed by tool name)."""

    grouped = resolve_skill_external_operations(conn, bindings)
    schemas = build_external_operation_tool_schemas(grouped)
    executors: dict[str, Any] = {}
    for schema in schemas:
        tool_name = schema["function"]["name"]

        def _make(name: str):
            def _execute(args: dict, *, _run_id: str | None = None) -> str:
                payload = dispatch_external_operation_tool(
                    tool_name=name,
                    args=args,
                    grouped=grouped,
                    run_id=_run_id,
                    write_test_mode=write_test_mode,
                )
                return json.dumps(payload, ensure_ascii=False)

            return _execute

        executors[tool_name] = _make(tool_name)
    return schemas, executors


def build_external_operation_run_proof(
    conn: Any, bindings: list[dict[str, str]]
) -> dict[str, Any]:
    """Deterministic external-operation snapshot for one run.

    Contains the binding hash, the live connection revisions and the operation
    execution-contract snapshots — the facts that are already true when the run
    is created. ``publish_version`` recomputes all three from the current owner
    and refuses any run whose recorded values differ, which is what makes an
    address change, a credential change or an in-place contract edit invalidate
    an older test.

    It deliberately does *not* record which writes were tested. A snapshot taken
    before the run starts can only state an intention, and an intention must
    never be able to satisfy a publish gate. The actual test modes come from
    ``executed_external_write_modes()`` over the run's host-written events.
    """

    from app.services.managed_external_connection_service import build_binding_proof

    return build_binding_proof(conn, bindings)


def redact_external_tool_args(args: dict) -> dict:
    """Observability projection: keep the target, drop every business value."""

    payload = args if isinstance(args, dict) else {}
    inputs = payload.get("inputs")
    return {
        "operation_id": str(payload.get("operation_id") or ""),
        "input_field_keys": sorted(inputs) if isinstance(inputs, dict) else [],
    }


def redact_external_tool_result(payload: dict) -> dict:
    """Observability projection: status and field names only, never values."""

    data = payload.get("data") if isinstance(payload, dict) else None
    return {
        "status": str((payload or {}).get("status") or ""),
        "connection_id": str((payload or {}).get("connection_id") or ""),
        "operation_id": str((payload or {}).get("operation_id") or ""),
        "effect": str((payload or {}).get("effect") or ""),
        "error_code": (payload or {}).get("error_code"),
        "response_field_keys": sorted(data) if isinstance(data, dict) else [],
        "duration_ms": int((payload or {}).get("duration_ms") or 0),
    }
