#!/usr/bin/env python3
"""Bind searchable KB documents to the Default Agent chat substrate."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import fetch_all, get_conn  # noqa: E402
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID  # noqa: E402
from app.services.kb_service import (  # noqa: E402
    bind_existing_doc,
    delete_binding,
    get_selectable_kb,
    list_skill_bindings,
    update_binding,
)
from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool  # noqa: E402


REPORT_SCHEMA_VERSION = "default_agent_kb_binding_report_v1"
SYSTEM_USER_ID = "system"


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)


def _normalize_doc_ids(values: list[str] | None) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values or []:
        doc_id = str(value or "").strip()
        if not doc_id or doc_id in seen:
            continue
        seen.add(doc_id)
        result.append(doc_id)
    return result


def _binding_by_doc_id(bindings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row.get("doc_id") or ""): row for row in bindings if str(row.get("doc_id") or "")}


def _validate_searchable_doc_ids(conn: Any, doc_ids: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    if not doc_ids:
        return [], []
    rows = fetch_all(
        conn,
        """
        SELECT doc_id, doc_title, index_status, is_searchable
          FROM kb_documents
         WHERE doc_id = ANY(%s)
        """,
        (doc_ids,),
    )
    by_id = {str(row.get("doc_id") or ""): row for row in rows}
    invalid: list[str] = []
    valid: list[dict[str, Any]] = []
    for doc_id in doc_ids:
        row = by_id.get(doc_id)
        if not row or row.get("is_searchable") is not True:
            invalid.append(doc_id)
        else:
            valid.append(row)
    return valid, invalid


def _global_unbound_searchable_docs(conn: Any) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.doc_type, d.version_label,
               d.kb_tier, d.visibility_scope, d.index_status, d.is_searchable
          FROM kb_documents d
         WHERE d.is_searchable IS TRUE
           AND (
                d.kb_tier = 'system'
             OR d.visibility_scope IN ('system', 'global')
           )
           AND NOT EXISTS (
                SELECT 1
                  FROM skill_kb_bindings skb
                 WHERE skb.skill_id = %s
                   AND skb.doc_id = d.doc_id
                   AND skb.enabled IS TRUE
                   AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
           )
         ORDER BY d.doc_title ASC, d.doc_id ASC
        """,
        (DEFAULT_AGENT_SKILL_ID,),
    )
    return [_doc_public(row) for row in rows]


def _doc_public(row: dict[str, Any]) -> dict[str, Any]:
    is_searchable = row.get("is_searchable")
    if is_searchable is None:
        is_searchable = row.get("index_status") == "success"
    return {
        "doc_id": row.get("doc_id"),
        "doc_title": row.get("doc_title"),
        "doc_type": row.get("doc_type"),
        "version_label": row.get("version_label"),
        "index_status": row.get("index_status"),
        "is_searchable": bool(is_searchable),
    }


def _binding_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "binding_id": row.get("binding_id"),
        "doc_id": row.get("doc_id"),
        "doc_title": row.get("doc_title"),
        "doc_type": row.get("doc_type"),
        "version_label": row.get("version_label"),
        "enabled": bool(row.get("enabled")),
        "priority": int(row.get("priority") or 0),
        "binding_role": row.get("binding_role") or "reference",
    }


def _readiness(conn: Any) -> dict[str, Any]:
    bindings = [
        _binding_public(row)
        for row in list_skill_bindings(conn, DEFAULT_AGENT_SKILL_ID)
        if bool(row.get("enabled")) and (row.get("binding_role") in (None, "", "reference"))
    ]
    builder = build_search_skill_kb_runtime_tool(
        conn,
        skill_id=DEFAULT_AGENT_SKILL_ID,
        user_id=SYSTEM_USER_ID,
        is_admin=True,
        kb_scope=None,
        linearrag_trace=[],
    )
    builder_available = builder is not None
    warnings: list[str] = []
    if not builder_available:
        warnings.append("tool_runtime_search_skill_kb_no_readable_docs")
    global_unbound = _global_unbound_searchable_docs(conn)
    if global_unbound:
        warnings.append("global_searchable_docs_require_manual_confirmation")
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "readiness_passed": builder_available,
        "builder_available": builder_available,
        "bound_reference_docs": bindings,
        "global_unbound_searchable_docs_requiring_manual_confirmation": global_unbound,
        "warnings": warnings,
    }


def _list_report(conn: Any) -> dict[str, Any]:
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "selectable_docs": [_doc_public(row) | {"already_bound": bool(row.get("already_bound"))} for row in get_selectable_kb(conn, DEFAULT_AGENT_SKILL_ID)],
        "readiness": _readiness(conn),
    }


def _bind(conn: Any, doc_ids: list[str], *, dry_run: bool) -> tuple[dict[str, Any], int]:
    valid_rows, invalid = _validate_searchable_doc_ids(conn, doc_ids)
    if invalid:
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "skill_id": DEFAULT_AGENT_SKILL_ID,
            "ok": False,
            "error": "doc_not_found_or_not_searchable",
            "invalid_doc_ids": invalid,
        }, 3
    existing = _binding_by_doc_id(list_skill_bindings(conn, DEFAULT_AGENT_SKILL_ID))
    operations: list[dict[str, Any]] = []
    for row in valid_rows:
        doc_id = str(row.get("doc_id") or "")
        binding = existing.get(doc_id)
        if binding and bool(binding.get("enabled")):
            operations.append({"action": "already_bound", "doc_id": doc_id})
            continue
        if dry_run:
            operations.append({"action": "would_enable" if binding else "would_bind", "doc_id": doc_id})
            continue
        if binding:
            update_binding(conn, DEFAULT_AGENT_SKILL_ID, str(binding.get("binding_id")), enabled=True)
            operations.append({"action": "enabled", "doc_id": doc_id})
        else:
            created = bind_existing_doc(conn, DEFAULT_AGENT_SKILL_ID, doc_id, binding_role="reference", enabled=True)
            operations.append({"action": "bound", "doc_id": doc_id, "binding_id": created.get("binding_id")})
    readiness = _readiness(conn)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "dry_run": dry_run,
        "operations": operations,
        "readiness": readiness,
    }, 0 if readiness["readiness_passed"] else 2


def _unbind(conn: Any, doc_ids: list[str], *, dry_run: bool) -> tuple[dict[str, Any], int]:
    existing = _binding_by_doc_id(list_skill_bindings(conn, DEFAULT_AGENT_SKILL_ID))
    operations: list[dict[str, Any]] = []
    for doc_id in doc_ids:
        binding = existing.get(doc_id)
        if not binding:
            operations.append({"action": "not_bound", "doc_id": doc_id})
            continue
        if dry_run:
            operations.append({"action": "would_unbind", "doc_id": doc_id, "binding_id": binding.get("binding_id")})
            continue
        delete_binding(conn, DEFAULT_AGENT_SKILL_ID, str(binding.get("binding_id")))
        operations.append({"action": "unbound", "doc_id": doc_id, "binding_id": binding.get("binding_id")})
    readiness = _readiness(conn)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "dry_run": dry_run,
        "operations": operations,
        "readiness": readiness,
    }, 0 if readiness["readiness_passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Bind KB documents to the Default Agent chat substrate")
    parser.add_argument("--list", action="store_true", help="List searchable KB documents and current readiness")
    parser.add_argument("--bind", nargs="+", metavar="DOC_ID", help="Bind searchable KB document ids")
    parser.add_argument("--unbind", nargs="+", metavar="DOC_ID", help="Unbind KB document ids")
    parser.add_argument("--dry-run", action="store_true", help="Show planned changes without writing")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.bind and args.unbind:
        print(_json({"ok": False, "error": "bind_and_unbind_are_mutually_exclusive"}))
        return 3
    with get_conn() as conn:
        if args.list:
            print(_json(_list_report(conn)))
            return 0
        if args.bind:
            report, code = _bind(conn, _normalize_doc_ids(args.bind), dry_run=bool(args.dry_run))
            if not args.dry_run and code != 3:
                conn.commit()
            print(_json(report))
            return code
        if args.unbind:
            report, code = _unbind(conn, _normalize_doc_ids(args.unbind), dry_run=bool(args.dry_run))
            if not args.dry_run and code != 3:
                conn.commit()
            print(_json(report))
            return code
        readiness = _readiness(conn)
        print(_json(readiness))
        return 0 if readiness["readiness_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
