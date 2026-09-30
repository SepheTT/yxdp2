#!/usr/bin/env python3
"""Prove what an external operation's result puts in front of the model.

Test-only. The persisted surfaces (run row, events, trace) can be scanned after
the fact, but "the secret and the undeclared payload never reached the model"
is a statement about the *input* of the model call, which nothing persists. So
this walks the real seam:

1. call the controlled fixture through the real ``execute_external_operation``
   — a real outbound HTTP request with the real credential;
2. hand its result to the real V2 ``llm`` node executor, with the LLM client
   replaced by a recorder at the narrowest boundary (``call_text``), so the
   exact prompt the platform would have sent is captured instead of sent;
3. negative-scan that captured prompt for the credential, the auth header, the
   undeclared response field and the undeclared business value.

No production logging is added and nothing is sent to a new service. This
supplements the real end-to-end runs; it does not replace them.

The reserved ``m6_fixture_hospital`` connection is deactivated in ``finally``
after each check, on success or failure; it is retained for audit. Other supplied
connections are not changed.

Run (fixture must be listening):

    PYTHONPATH=backend python3 scripts/validation/workflow_v2_model_context_redaction_check.py \\
        --connection m6_fixture_hospital --operation read_patient --patient P-0001
"""

from __future__ import annotations

import argparse
import json
from typing import Any
from unittest.mock import MagicMock


M6_FIXTURE_CONNECTION = "m6_fixture_hospital"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--connection", required=True)
    parser.add_argument("--operation", required=True)
    parser.add_argument("--patient", required=True)
    parser.add_argument("--sentinels", default="", help="extra strings to scan for, comma separated")
    args = parser.parse_args()

    # This reserved test fixture is never left in the production catalog,
    # including failed external reads and prompt checks. Other connections are
    # caller-owned and are not changed by this helper.
    try:
        return _check_model_context(args)
    finally:
        if args.connection == M6_FIXTURE_CONNECTION:
            deactivate_m6_fixture()


def deactivate_m6_fixture() -> None:
    from app.core.database import get_conn
    from app.services.managed_external_connection_service import get_connection, update_connection

    with get_conn() as conn:
        connection = get_connection(conn, M6_FIXTURE_CONNECTION)
        if connection["status"] == "active":
            update_connection(conn, M6_FIXTURE_CONNECTION, {"status": "inactive"}, actor="m6-validation-cleanup")


def _check_model_context(args: argparse.Namespace) -> int:
    from app.services.general_workflow_v2_executors import NODE_EXECUTORS, RuntimeValue
    from app.services.managed_external_operation_executor import execute_external_operation

    # -- 1. the real outbound call -----------------------------------------
    result = execute_external_operation(
        connection_id=args.connection,
        operation_id=args.operation,
        effect="read",
        inputs={"patient_no": args.patient},
    )
    payload = result.data if hasattr(result, "data") else (result or {}).get("data")
    if getattr(result, "status", "") != "success":
        print(json.dumps({"error": "external read did not succeed",
                          "status": getattr(result, "status", None),
                          "error_code": getattr(result, "error_code", None)}, ensure_ascii=False))
        return 2
    projected = json.dumps(payload, ensure_ascii=False)

    # -- 2. the real prompt assembly, captured at the client boundary ------
    captured: list[dict[str, Any]] = []

    def record_llm_invoke(*, system_prompt: str, user_message: str, **kwargs):
        """The exact seam the coordinator wires: everything the node would send."""
        captured.append({"system_prompt": system_prompt, "user_message": user_message,
                         "generation": {k: str(v) for k, v in kwargs.items()}})
        return "（本次不调用模型，仅记录提示词）"

    node = {
        "id": "gen_1", "type": "llm", "node_version": 1, "label": "生成摘要",
        "position": {"x": 0, "y": 0}, "error_policy": {"mode": "stop", "max_attempts": 1},
        "config": {
            "prompt_template": "根据下面的外部数据写一句摘要：{{data}}",
            "inputs": {"data": {"scope": "node", "node_id": "read_1", "output_key": "data", "path": []}},
            "output": {"mode": "text", "json_schema": None},
            "generation": {"temperature": 0.0, "max_tokens": 200},
        },
    }
    # The template renders a text variable, which is what a real flow does with
    # an external read: `template_transform`/`llm` consume the projected fields.
    resolver = MagicMock()
    resolver.resolve.return_value = RuntimeValue(value=json.dumps(payload, ensure_ascii=False))
    ctx = MagicMock()
    ctx.llm_invoke = record_llm_invoke
    ctx.check_budget.return_value = None

    executor = NODE_EXECUTORS["llm"]
    try:
        executor(ctx, node, resolver)
    except Exception as exc:  # noqa: BLE001 - the capture is the point
        captured.append({"executor_error": f"{type(exc).__name__}: {exc}"})

    surface = json.dumps(captured, ensure_ascii=False)

    # -- 3. negative scan ---------------------------------------------------
    sentinels = {
        "undeclared_response_field": "FIXTURE-PAYLOAD-SENTINEL-6f2a1c",
        "undeclared_business_value": "样例抗生素A",
        "auth_header_name": "Authorization",
        "bearer_literal": "Bearer ",
    }
    for extra in [item.strip() for item in args.sentinels.split(",") if item.strip()]:
        sentinels[f"extra:{extra[:12]}"] = extra

    report = {
        "connection": args.connection, "operation": args.operation,
        "projected_response_keys": sorted(payload) if isinstance(payload, dict) else None,
        "projected_bytes": len(projected),
        "model_surface_captures": len(captured),
        "model_surface_bytes": len(surface),
        "hits_in_projected_result": {k: projected.count(v) for k, v in sentinels.items()},
        "hits_in_model_surface": {k: surface.count(v) for k, v in sentinels.items()},
        # Shown so a reader can tell a real capture from a vacuous one: a scan
        # over an empty surface proves nothing.
        "model_surface_preview": surface[:400],
        "captured_prompt_contains_projected_value": any(
            str(value) in surface for value in (payload or {}).values()
        ) if isinstance(payload, dict) else False,
    }
    report["pass"] = (
        bool(captured)
        and report["captured_prompt_contains_projected_value"]
        and all(v == 0 for v in report["hits_in_projected_result"].values())
        and all(v == 0 for v in report["hits_in_model_surface"].values())
    )
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
