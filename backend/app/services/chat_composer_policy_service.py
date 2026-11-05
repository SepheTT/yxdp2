"""Read-only projection of the existing fixed-document send boundary.

No session/asset writes, no version replacement, and no patient-record policy.
The message ingress re-evaluates it before accepting a user message.
"""
from __future__ import annotations

import json
from typing import Any

from app.services import document_distillation_lifecycle_service as lifecycle
from app.services.library_access_service import resolve_readable_doc_ids

_FIXED_TYPES = {"distilled_document_validation", "document_source_qa", "distilled_document_set_qa", "controlled_document_scope_qa"}
_CHANGED = {"document_version_superseded", "document_context_content_hash_mismatch", "document_context_version_mismatch", "document_source_context_mismatch", "document_knowledge_updated_new_session_required"}
_DENIED = {"document_set_not_readable", "document_retrieval_authorization_required", "DOCUMENT_SOURCE_QA_FORBIDDEN"}


def _object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("composer_context_invalid")
    return value


def _check_access(conn: Any, entries: list[dict[str, Any]], user: Any) -> None:
    if str(user.role or "").lower() == "admin":
        return
    ids = [str(entry.get("kb_doc_id") or entry.get("source_document_id") or "") for entry in entries]
    readable = set(resolve_readable_doc_ids(conn, user_id=user.user_id, is_admin=False, requested_doc_ids=ids))
    for entry in entries:
        doc_id = str(entry.get("kb_doc_id") or entry.get("source_document_id") or "")
        if not doc_id or doc_id not in readable:
            raise ValueError("document_retrieval_authorization_required")


def _latest_target(conn: Any, context: dict[str, Any], user: Any) -> dict[str, Any] | None:
    entries = context.get("documents") if context.get("context_type") in {"distilled_document_set_qa", "controlled_document_scope_qa"} else [context]
    if not isinstance(entries, list) or not entries or any(not isinstance(entry, dict) for entry in entries):
        return None
    # Library source versions use a different API and are not distilled documents.
    if any(entry.get("source_owner_type") == "library_document" for entry in entries):
        return None
    ids = [str(entry.get("document_id") or "") for entry in entries]
    if any(not value for value in ids):
        return None
    # This is the same permission/current-version resolver as the create endpoint.
    lifecycle.resolve_document_set_chat_context(conn, ids, user_id=user.user_id, is_admin=user.role == "admin")
    if len(ids) == 1 and context.get("context_type") not in {"distilled_document_set_qa", "controlled_document_scope_qa"} and user.role == "admin":
        return {"kind": "distilled_document", "document_id": ids[0]}
    return {"kind": "document_set", "document_ids": ids}


def _project_policy(conn: Any, session: dict[str, Any], *, current_user: Any) -> dict[str, Any]:
    state = session.get("runtime_lifecycle_state")
    if state and state != "open":
        return {"can_send": False, "reason_code": "session_lifecycle_unavailable", "reason": "会话正在清理或状态异常，暂时不能发送。"}
    if session.get("session_type") == "patient_record":
        return {"can_send": True}
    raw = session.get("document_context_json")
    try:
        if not raw and session.get("controlled_publication_contract_json"):
            raw = _object(session["controlled_publication_contract_json"]).get("document_context")
        if not raw:
            return {"can_send": True}
        context = _object(raw)
        kind = context.get("context_type")
        if kind not in _FIXED_TYPES:
            return {"can_send": False, "reason_code": "composer_context_invalid", "reason": "固定资料范围无效，不能继续提问。"}
        if kind in {"distilled_document_set_qa", "controlled_document_scope_qa"}:
            context = lifecycle.upgrade_legacy_document_set_context(conn, {**context, "context_type": "distilled_document_set_qa"})
            entries = context.get("documents")
            if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
                raise ValueError("document_set_context_invalid")
            lifecycle.validate_document_set_context(conn, context)
            _check_access(conn, entries, current_user)
        elif kind == "document_source_qa":
            lifecycle.validate_pinned_source_context(conn, context)
            _check_access(conn, [context], current_user)
        else:
            context = lifecycle.upgrade_legacy_pinned_context(conn, context)
            lifecycle.validate_pinned_context(conn, context)
            _check_access(conn, [context], current_user)
        return {"can_send": True}
    except ValueError as exc:
        code = str(exc)
        if code in _DENIED:
            return {"can_send": False, "reason_code": "document_not_accessible", "reason": "你已无权访问所选资料，不能继续提问。"}
        policy: dict[str, Any] = {
            "can_send": False,
            "reason_code": code,
            "reason": "此会话固定的资料版本已变化，不能继续提问。" if code in _CHANGED else "所选资料已失效或当前不可用，不能继续提问。",
        }
        if code in _CHANGED:
            try:
                target = _latest_target(conn, context, current_user)
                if target:
                    policy["latest_target"] = target
            except ValueError as latest_error:
                if str(latest_error) in _DENIED:
                    return {"can_send": False, "reason_code": "document_not_accessible", "reason": "你已无权访问所选资料，不能继续提问。"}
        return policy


def get_composer_policy(conn: Any, session: dict[str, Any], *, current_user: Any) -> dict[str, Any]:
    try:
        # Roll back failed reads to a savepoint so session GET can still return
        # its history and the unavailable policy after a database read error.
        with conn.transaction():
            return _project_policy(conn, session, current_user=current_user)
    except Exception:
        return {"can_send": False, "reason_code": "composer_policy_read_failed", "reason": "暂时无法核实资料状态，请稍后刷新重试。"}


def require_composer_send_allowed(conn: Any, session: dict[str, Any], *, current_user: Any) -> None:
    from fastapi import HTTPException
    policy = get_composer_policy(conn, session, current_user=current_user)
    if not policy["can_send"]:
        raise HTTPException(409, {"code": policy["reason_code"], "message": policy["reason"], "composer_policy": policy})
