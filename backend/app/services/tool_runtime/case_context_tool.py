from __future__ import annotations

from typing import Any

from app.services.tool_runtime.case_context_snapshot import (
    CASE_CONTEXT_SCHEMA_VERSION,
    normalize_case_context_snapshot,
)
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult


READ_CASE_CONTEXT_TOOL_NAME = "read_case_context"
_SECTIONS = {"all", "patient_context", "patient_facts", "clinical_facts", "documents", "metadata"}

READ_CASE_CONTEXT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": READ_CASE_CONTEXT_TOOL_NAME,
        "description": (
            "Return the platform-provided synthetic case context snapshot attached to this run. "
            "This tool does not read raw documents, search the knowledge base, or validate conclusions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": sorted(_SECTIONS),
                    "default": "all",
                },
            },
        },
    },
}


def _metadata(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": snapshot.get("schema_version"),
        "source": snapshot.get("source"),
        "case_id": snapshot.get("case_id"),
        "case_version": snapshot.get("case_version"),
        "document_count": len(snapshot.get("documents") or []),
        "warnings": list(snapshot.get("warnings") or []),
    }


def _section_payload(snapshot: dict[str, Any], section: str) -> Any:
    if section == "all":
        return {
            "patient_context": dict(snapshot.get("patient_context") or {}),
            "patient_facts": dict(snapshot.get("patient_facts") or {}),
            "clinical_facts": dict(snapshot.get("clinical_facts") or {}),
            "documents": [dict(item) for item in snapshot.get("documents") or []],
            "metadata": _metadata(snapshot),
        }
    if section == "metadata":
        return _metadata(snapshot)
    if section == "documents":
        return [dict(item) for item in snapshot.get("documents") or []]
    return dict(snapshot.get(section) or {})


def build_read_case_context_runtime_tool(snapshot: dict[str, Any]) -> ToolBuilder:
    normalized = normalize_case_context_snapshot(snapshot)
    if normalized is None:
        raise ValueError("case_context_missing")

    def _dispatch(args: dict[str, Any]) -> ToolDispatchResult:
        section = str((args or {}).get("section") or "all").strip() or "all"
        if section not in _SECTIONS:
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": "case_context_section_invalid",
                    "section": section,
                }
            )
        return ToolDispatchResult(
            {
                "ok": True,
                "section": section,
                "schema_version": CASE_CONTEXT_SCHEMA_VERSION,
                "source": normalized.get("source"),
                "case_id": normalized.get("case_id"),
                "case_version": normalized.get("case_version"),
                "context": _section_payload(normalized, section),
                "warnings": list(normalized.get("warnings") or []),
            }
        )

    return ToolBuilder(
        schema=READ_CASE_CONTEXT_SCHEMA,
        build_executor=lambda _run_ctx, _dispatch_ctx: _dispatch,
        redact_result=redact_read_case_context_trace_payload,
        display_projection=display_read_case_context,
    )


def display_read_case_context(_args: dict[str, Any], _payload: dict[str, Any] | None = None) -> dict[str, str]:
    return {"display_title": "读取病例上下文", "display_summary": "读取结构化病例事实"}


def redact_read_case_context_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    context = payload.get("context")
    section = str(payload.get("section") or "")
    summary: dict[str, Any] = {
        "ok": bool(payload.get("ok")),
        "tool": READ_CASE_CONTEXT_TOOL_NAME,
        "section": section,
        "schema_version": payload.get("schema_version"),
        "source": payload.get("source"),
        "context_redacted": True,
    }
    if not payload.get("ok"):
        summary["error"] = str(payload.get("error") or "")[:200]
        return summary

    if isinstance(context, dict):
        all_context = context if section == "all" else {section: context}
        patient_context = all_context.get("patient_context") if isinstance(all_context.get("patient_context"), dict) else {}
        patient_facts = all_context.get("patient_facts") if isinstance(all_context.get("patient_facts"), dict) else {}
        clinical_facts = all_context.get("clinical_facts") if isinstance(all_context.get("clinical_facts"), dict) else {}
        documents = all_context.get("documents") if isinstance(all_context.get("documents"), list) else []
        summary.update(
            {
                "patient_context_keys": sorted(str(key) for key in patient_context.keys()),
                "patient_fact_keys": sorted(str(key) for key in patient_facts.keys()),
                "clinical_fact_keys": sorted(str(key) for key in clinical_facts.keys()),
                "doc_count": len(documents),
            }
        )
    elif isinstance(context, list):
        summary["doc_count"] = len(context)
    return summary
