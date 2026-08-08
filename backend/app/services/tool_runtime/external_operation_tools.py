"""tool_runtime_v1 adapter for the two fixed managed-external-operation tools.

This module only adapts. Schema text, host re-validation, execution, single-send
protection and redaction all live in
``app.services.external_operation_skill_tools`` /
``app.services.managed_external_operation_executor`` so the ``default`` and
``deep_agent`` runtimes cannot drift apart.
"""

from __future__ import annotations

from typing import Any

from app.services.external_operation_skill_tools import (
    READ_EXTERNAL_DATA_TOOL,
    WRITE_EXTERNAL_DATA_TOOL,
    build_external_operation_tool_schemas,
    dispatch_external_operation_tool,
    redact_external_tool_args,
    redact_external_tool_result,
)
from app.services.managed_external_operation_executor import STATUS_SUCCESS
from app.services.tool_runtime.registry import (
    Realm,
    ToolBuilder,
    ToolDispatchResult,
    ToolSpec,
)


def build_external_operation_tool_specs(grouped: dict[str, list[dict[str, Any]]]) -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    if grouped.get("read"):
        specs.append(
            ToolSpec(
                name=READ_EXTERNAL_DATA_TOOL,
                realm=Realm.HOST_EXTERNAL_OPERATION,
                access="read",
                side_effect=False,
                mints_evidence=False,
            )
        )
    if grouped.get("write"):
        specs.append(
            ToolSpec(
                name=WRITE_EXTERNAL_DATA_TOOL,
                realm=Realm.HOST_EXTERNAL_OPERATION,
                access="write",
                side_effect=True,
                mints_evidence=False,
            )
        )
    return specs


def _as_tool_runtime_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Translate the shared executor's status contract into Tool Runtime's.

    The two contracts disagree on one word. The shared executor answers with
    ``status`` (``success`` / ``failed`` / ``needs_manual_confirmation``), while
    Tool Runtime decides ``tool_call_finished`` vs ``tool_call_failed`` from a
    boolean ``ok``. A missing key reads as false, so every managed external
    operation — including the ones that really succeeded and really wrote to the
    external system — was recorded as a failed tool call, next to a display
    summary that said ``success``.

    Translating here is the whole fix: the shared executor keeps its own
    contract (the default runtime reads ``status`` and must not change), and
    only the value Tool Runtime asks for is added. ``needs_manual_confirmation``
    is deliberately *not* ok: an unknown write is exactly the case a run must
    not present as a completed call.
    """

    if not isinstance(payload, dict):
        return {"ok": False}
    if "ok" in payload:
        return payload
    return {**payload, "ok": str(payload.get("status") or "") == STATUS_SUCCESS}


def _display(args: dict, payload: dict | None) -> dict:
    operation_id = str((args or {}).get("operation_id") or "")
    if payload is None:
        return {"summary": f"调用外部系统操作 {operation_id}"}
    status = str(payload.get("status") or "")
    return {"summary": f"外部系统操作 {operation_id}：{status}"}


def build_external_operation_tool_catalog(
    grouped: dict[str, list[dict[str, Any]]]
) -> dict[str, ToolBuilder]:
    schemas = {schema["function"]["name"]: schema for schema in build_external_operation_tool_schemas(grouped)}
    catalog: dict[str, ToolBuilder] = {}
    for tool_name, schema in schemas.items():

        def _make(name: str):
            def _build(run_ctx, dispatch_ctx):
                def _execute(args: dict) -> ToolDispatchResult:
                    payload = dispatch_external_operation_tool(
                        tool_name=name,
                        args=args,
                        grouped=grouped,
                        run_id=str(getattr(run_ctx, "run_id", "") or ""),
                        write_test_mode=str(
                            getattr(dispatch_ctx, "external_write_test_mode", "real") or "real"
                        ),
                    )
                    return ToolDispatchResult(_as_tool_runtime_payload(payload))

                return _execute

            return _build

        catalog[tool_name] = ToolBuilder(
            schema=schema,
            build_executor=_make(tool_name),
            redact_args=redact_external_tool_args,
            redact_result=redact_external_tool_result,
            display_projection=_display,
        )
    return catalog
