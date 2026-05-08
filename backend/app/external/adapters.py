"""Adapter protocol and V0 adapter implementations for the external facade."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.services.general_task_service import create_general_task

logger = logging.getLogger(__name__)

_EXTERNAL_OPTION_DENYLIST = {
    "kb_scope",
    "data_source_scope",
    "rule_scope",
    "skill_run_context",
    "safe_mode",
    "mode",
    "client_reference_id",
}


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return default


@dataclass(frozen=True)
class AdapterRunRef:
    kind: str
    run_id: str

    def to_json(self) -> str:
        return dumps_json({"kind": self.kind, "run_id": self.run_id})


@dataclass(frozen=True)
class AdapterSyncResult:
    status: str
    result_json: dict[str, Any] | None = None
    error_json: dict[str, Any] | None = None
    completed_at: Any | None = None


@dataclass(frozen=True)
class AdapterCancelResult:
    cancelled: bool
    internal_status: str | None = None


class ExternalSkillAdapter(Protocol):
    adapter_kind: str

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        ...

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ...

    def request_cancel(self, conn: Any, run_row: dict[str, Any]) -> AdapterCancelResult:
        ...


def _public_internal_error(message: str) -> dict[str, str]:
    return {"code": "INTERNAL_RUN_FAILED", "message": message}


def _general_payload_from_external(run_row: dict[str, Any]) -> dict[str, Any]:
    request = _loads_json(run_row.get("request_json"), {})
    if not isinstance(request, dict):
        request = {}
    input_payload = request.get("input") if isinstance(request.get("input"), dict) else {}
    options = request.get("options") if isinstance(request.get("options"), dict) else {}
    input_text = (
        input_payload.get("input_text")
        or input_payload.get("question")
        or input_payload.get("prompt")
        or ""
    )
    if not input_text and input_payload:
        input_text = json.dumps(input_payload, ensure_ascii=False)
    sanitized_options = {
        str(key): value
        for key, value in options.items()
        if not str(key).startswith("_") and str(key) not in _EXTERNAL_OPTION_DENYLIST
    }
    return {
        "skill_id": run_row.get("skill_id"),
        "input_text": str(input_text or ""),
        "input_files": [],
        "options": sanitized_options,
    }


class GeneralJsonSkillAdapter:
    adapter_kind = "general_json_skill"

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        if artifacts:
            raise ValueError("general_json_skill does not accept file artifacts")
        runtime_options = _loads_json(run_row.get("runtime_options_json"), {})
        if isinstance(runtime_options, dict) and runtime_options.get("kb_doc_ids"):
            raise ValueError("general_json_skill does not support kb_doc_ids in V0")
        payload = _general_payload_from_external(run_row)
        result = create_general_task(
            conn,
            payload,
            user_id=str(run_row.get("facade_user_id") or "system"),
            is_admin=False,
            external_run_id=str(run_row.get("external_run_id") or ""),
            skill_version_id=str(run_row.get("skill_version_id") or ""),
        )
        run_id = str(result.get("run_id") or "")
        if not run_id:
            raise RuntimeError("general task did not return run_id")
        return AdapterRunRef(kind="general_run", run_id=run_id)

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "general_run" or not ref.get("run_id"):
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("missing internal general run reference"),
                completed_at=utc_now_iso(),
            )
        general = fetch_one(
            conn,
            """
            SELECT run_id, status, output, output_object_json, output_file_id,
                   output_file_name, error_text, ended_at
            FROM general_runs
            WHERE run_id = %s
            """,
            (ref["run_id"],),
        )
        if not general:
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("internal general run not found"),
                completed_at=utc_now_iso(),
            )
        status = str(general.get("status") or "")
        if status in {"queued", "running"}:
            return AdapterSyncResult(status="running")
        if status == "success":
            output_object = _loads_json(general.get("output_object_json"), None)
            if isinstance(output_object, dict):
                result = output_object
            else:
                result = {"output": general.get("output") or ""}
            if general.get("output_file_id"):
                result["output_file_id"] = general.get("output_file_id")
                result["output_file_name"] = general.get("output_file_name")
            return AdapterSyncResult(status="succeeded", result_json=result, completed_at=general.get("ended_at"))
        if status == "cancelled":
            return AdapterSyncResult(status="cancelled", completed_at=general.get("ended_at") or utc_now_iso())
        return AdapterSyncResult(
            status="failed",
            error_json=_public_internal_error(str(general.get("error_text") or "internal general run failed")),
            completed_at=general.get("ended_at") or utc_now_iso(),
        )

    def request_cancel(self, conn: Any, run_row: dict[str, Any]) -> AdapterCancelResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "general_run" or not ref.get("run_id"):
            return AdapterCancelResult(cancelled=False)
        run_id = str(ref["run_id"])
        now = utc_now_iso()
        execute(
            conn,
            "UPDATE general_runs SET cancel_requested_at = COALESCE(cancel_requested_at, %s) WHERE run_id = %s",
            (now, run_id),
        )
        updated = fetch_one(
            conn,
            """
            UPDATE general_runs
            SET status = 'cancelled',
                ended_at = COALESCE(ended_at, %s),
                error_text = COALESCE(error_text, %s)
            WHERE run_id = %s
              AND status IN ('queued', 'running')
            RETURNING status
            """,
            (now, "external_cancel", run_id),
        )
        return AdapterCancelResult(cancelled=bool(updated), internal_status="cancelled" if updated else None)


_ADAPTERS: dict[str, ExternalSkillAdapter] = {
    GeneralJsonSkillAdapter.adapter_kind: GeneralJsonSkillAdapter(),
}


def get_adapter(adapter_kind: str) -> ExternalSkillAdapter | None:
    return _ADAPTERS.get(str(adapter_kind or ""))
