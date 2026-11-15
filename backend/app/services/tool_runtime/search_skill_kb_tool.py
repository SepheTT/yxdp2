from __future__ import annotations

from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text, figure_text_notice

import time
from typing import Any, Callable

from app.core.database import fetch_all
from app.retrieval.query_priority_terms import augment_query_with_source_constraints
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult, ToolSpec, Realm

SEARCH_SKILL_KB_SPEC = ToolSpec("search_skill_kb", Realm.HOST_DB, "read", False, True,
                               required_context=("user_id", "is_admin"))


SEARCH_SKILL_KB_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_skill_kb",
        "description": (
            "搜索当前会话有权访问的知识库文档，并返回可用于回答的原文片段和来源。"
            "结果中的 content 是可引用原文；parent_context 仅用于理解相邻片段关系和消歧，"
            "不可作为答案事实来源或引用依据。section_path、table_title 只说明片段所属章节和表格，"
            "不是原文，不可引用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索查询词"},
                "top_k": {
                    "type": "integer",
                    "description": "返回条数，默认 5，最大 20",
                },
            },
            "required": ["query"],
        },
    },
}

_DEFAULT_AGENT_PROVIDER_RECALL_BUDGET = 90
_DEFAULT_AGENT_CANDIDATE_POOL_LIMIT = 18
_DEFAULT_AGENT_RERANK_LIMIT = 10
_DEFAULT_AGENT_MODEL_VISIBLE_EVIDENCE = 5
_MAX_MODEL_VISIBLE_EVIDENCE = 12
_MAX_MODEL_VISIBLE_PARENT_CONTEXT_CHARS = 800


# Host bookkeeping the model never uses; it is resent on every later call.
_HOST_ONLY_SEARCH_KEYS = ("retrieval_trace", "retrieval_receipt")
_HOST_ONLY_RESULT_KEYS = ("retrieval_scores", "retrieval_mode", "ref_id", "version_id")


def model_visible_search_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """The audit already recorded the full payload; the model keeps passages and locators."""
    visible = {k: v for k, v in payload.items() if k not in _HOST_ONLY_SEARCH_KEYS}
    if isinstance(visible.get("results"), list):
        visible["results"] = [{k: v for k, v in item.items() if k not in _HOST_ONLY_RESULT_KEYS}
                              if isinstance(item, dict) else item for item in visible["results"]]
    return visible


def redact_search_skill_kb_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    redacted = dict(payload or {})
    results = redacted.get("results")
    if isinstance(results, list):
        redacted_results = []
        for item in results:
            if isinstance(item, dict) and isinstance(item.get("content"), str):
                item = {**item, "content": {"chars": len(item["content"])}}
            if isinstance(item, dict) and isinstance(item.get("parent_context"), dict):
                parent_context = dict(item["parent_context"])
                if isinstance(parent_context.get("text"), str):
                    parent_context["text"] = {"chars": len(parent_context["text"])}
                item = {**item, "parent_context": parent_context}
            redacted_results.append(item)
        redacted["results"] = redacted_results
    return redacted


def _normalize_kb_scope(kb_scope: dict[str, Any] | None) -> dict[str, list[str]]:
    payload = kb_scope if isinstance(kb_scope, dict) else {}
    return {
        "collection_ids": [
            str(item or "").strip()
            for item in (payload.get("collection_ids") or [])
            if str(item or "").strip()
        ],
        "doc_ids": [
            str(item or "").strip()
            for item in (payload.get("doc_ids") or [])
            if str(item or "").strip()
        ],
    }


def _resolve_bound_doc_ids(
    conn: Any,
    *,
    skill_id: str,
    user_id: str,
    is_admin: bool,
    kb_scope: dict[str, Any] | None,
) -> list[str]:
    try:
        from app.services.kb_service import list_bound_doc_ids_for_skills  # noqa: F401
    except ModuleNotFoundError:
        return []
    from app.services.library_access_service import resolve_readable_doc_ids_for_skill

    readable_doc_ids = resolve_readable_doc_ids_for_skill(
        conn,
        user_id=user_id,
        is_admin=is_admin,
        skill_id=skill_id,
    )
    explicit_kb_scope = _normalize_kb_scope(kb_scope)
    selected_doc_id_set = {
        str(item or "").strip()
        for item in explicit_kb_scope["doc_ids"]
        if str(item or "").strip()
    }
    selected_doc_collection_id_set = {
        str(item or "").strip()
        for item in explicit_kb_scope["collection_ids"]
        if str(item or "").strip()
    }
    if selected_doc_collection_id_set and not selected_doc_id_set:
        scoped_rows = fetch_all(
            conn,
            """
            SELECT d.doc_id, f.folder_id
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            LEFT JOIN files f ON f.file_id = d.source_file_id
            WHERE skb.skill_id = %s
              AND skb.enabled IS TRUE
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
              AND d.is_searchable IS TRUE
            """,
            (skill_id,),
        )
        allowed_doc_ids = {
            str(row.get("doc_id") or "")
            for row in scoped_rows
            if str(row.get("folder_id") or "") in selected_doc_collection_id_set
        }
        readable_doc_ids = [doc_id for doc_id in readable_doc_ids if doc_id in allowed_doc_ids]
    if selected_doc_id_set:
        readable_doc_ids = [doc_id for doc_id in readable_doc_ids if doc_id in selected_doc_id_set]
    return readable_doc_ids


def build_search_skill_kb_runtime_tool(
    conn: Any,
    *,
    skill_id: str,
    user_id: str,
    is_admin: bool,
    kb_scope: dict[str, Any] | None,
    linearrag_trace: list[dict],
    bound_doc_ids: list[str] | None = None,
    dual_layer_scope: dict[str, list[str]] | None = None,
    receipt_minter: Callable[[dict[str, Any]], str | None] | None = None,
) -> ToolBuilder | None:
    """Build the tool-runtime `search_skill_kb` tool.

    `receipt_minter` is opt-in and forwarded to the payload executor: it sees the
    host hits with only the served raw text and may mint grounding receipts for them.
    Callers that pass nothing get today's behaviour verbatim.
    """
    if bound_doc_ids is None:
        bound_doc_ids = _resolve_bound_doc_ids(
            conn,
            skill_id=skill_id,
            user_id=user_id,
            is_admin=is_admin,
            kb_scope=kb_scope,
        )
    source_run_ids = list((dual_layer_scope or {}).get("document_source_run_ids") or [])
    if not bound_doc_ids and not source_run_ids:
        return None

    execute = build_search_skill_kb_payload_executor(
        conn,
        skill_id=skill_id,
        bound_doc_ids=bound_doc_ids,
        linearrag_trace=linearrag_trace,
        dual_layer_scope=dual_layer_scope,
        receipt_minter=receipt_minter,
        actor_user_id=user_id,
    )
    search_count = 0

    def _dispatch(
        args: dict[str, Any],
        dispatch_ctx: Any,
        run_ctx: Any,
    ) -> ToolDispatchResult:
        nonlocal search_count
        audit_context = (
            run_ctx.audit_source_context
            if isinstance(getattr(run_ctx, "audit_source_context", None), dict)
            else {}
        )
        persisted_ordinal = audit_context.get("default_agent_kb_search_ordinal")
        try:
            persisted_ordinal = int(persisted_ordinal) if persisted_ordinal is not None else None
        except (TypeError, ValueError):
            persisted_ordinal = None
        max_searches = 1  # Default Agent only; skills use the native loop budget.
        from app.services.material_blocks.medication_lookup import HOST_MEDICATION_LOOKUP
        host_lookup = HOST_MEDICATION_LOOKUP.get() and dual_layer_scope is None
        limit_reached = (
            persisted_ordinal > max_searches
            if dual_layer_scope is not None and persisted_ordinal is not None
            else search_count >= max_searches
        )
        if dual_layer_scope is not None and limit_reached and not host_lookup:
            payload = {
                "ok": False,
                "error": (
                    f"本轮知识库检索已达到 {max_searches} 次上限。请使用已有检索结果直接作答，"
                    "不要继续调用 search_skill_kb。"
                ),
                "error_code": "search_limit_reached",
                "search_limit_reached": True,
            }
            _record_kb_search_audit(args, payload, dispatch_ctx)
            return ToolDispatchResult(payload)
        search_count += int(not host_lookup)
        execution_args = dict(args)
        fidelity = None
        if dual_layer_scope is not None:
            fidelity = augment_query_with_source_constraints(
                str(args.get("query") or ""),
                audit_context.get("current_user_message"),
            )
            execution_args["query"] = fidelity.effective_query
        # The internal run identity comes only from the host's persisted
        # RunToolContext.  Tool arguments are model-controlled and must never
        # be able to supply or replace this authority.
        execution_args.pop("_runtime_general_run_id", None)
        persisted_run_id = str(getattr(run_ctx, "run_id", "") or "").strip()
        if persisted_run_id:
            execution_args["_runtime_general_run_id"] = str(
                persisted_run_id
            )
        payload = execute(execution_args)
        effective_args = {**args, "query": execution_args.get("query", args.get("query"))}
        if fidelity is not None:
            payload["query_fidelity"] = {
                "source_status": fidelity.source_status,
                "augmented": bool(
                    fidelity.appended_constraint_count or fidelity.appended_intent_count
                ),
                "appended_constraint_count": fidelity.appended_constraint_count,
                "appended_intent_count": fidelity.appended_intent_count,
            }
        _record_kb_search_audit(effective_args, payload, dispatch_ctx)
        if "error" in payload:
            return ToolDispatchResult({"ok": False, **payload})
        if remember_returned(dispatch_ctx, payload.get("results")):
            payload["notice"] = (DEFAULT_AGENT_NOTHING_NEW_NOTICE if dual_layer_scope is not None
                                 else NOTHING_NEW_NOTICE)
        ledger = getattr(dispatch_ctx, "evidence_ledger", None)
        results = payload.get("results")
        if isinstance(ledger, EvidenceTokenLedger) and isinstance(results, list):
            query = str(execution_args.get("query", "")).strip()
            for idx, result in enumerate(results):
                if not isinstance(result, dict):
                    continue
                token = ledger.mint_search_result(
                    tool_name="search_skill_kb",
                    query=query,
                    result_index=idx,
                    result=result,
                )
                result["evidence_token_id"] = token.token_id
        return ToolDispatchResult({"ok": True, **model_visible_search_payload(payload)})

    return ToolBuilder(
        schema=SEARCH_SKILL_KB_SCHEMA,
        build_executor=lambda run_ctx, dispatch_ctx: (
            lambda args: _dispatch(args, dispatch_ctx, run_ctx)
        ),
        redact_result=redact_search_skill_kb_trace_payload,
        display_projection=(
            display_document_rag_search
            if dual_layer_scope is not None
            else display_search_skill_kb
        ),
    )


# Skill runs (record, table, document): every format has a needs-manual exit, so
# "submit now" holds; the field that carries it is named by each skill's own prompt.
NOTHING_NEW_NOTICE = ("本次检索结果都已在本次运行中返回过。本次未取得新的相关原文，不能据此判断资料是否还有相关内容。"
                      "本主题不要再调用 search_skill_kb，换词或原样重复都不行。"
                      "现在就按已有结果提交本主题的结论：能判断的照常判断，"
                      "查不到依据的项标为需人工并写明缺哪类依据，不要编造。")
# Default Agent answers in chat: there is nothing to submit or mark.
DEFAULT_AGENT_NOTHING_NEW_NOTICE = ("本次检索结果都已在本轮返回过。本次未取得新的相关原文，不能据此判断资料是否还有相关内容。"
                                    "本主题不要再调用 search_skill_kb，换词或原样重复都不行。"
                                    "现在就基于已返回的资料作答，查不到的写明缺口，不要编造。")


def remember_returned(dispatch_ctx: Any, results: Any) -> bool:
    """Record the KB chunks this run has delivered (searched or read).

    True when there were chunks and every one had been delivered before: rephrasing
    that only finds what this run already has is a signal to stop searching.
    """
    ids = {r["source_chunk_id"] for r in results or [] if isinstance(r, dict) and r.get("source_chunk_id")}
    if dispatch_ctx is None:  # no run to remember for
        return False
    seen = getattr(dispatch_ctx, "kb_returned_chunk_ids", None)
    if seen is None:
        seen = set()
        setattr(dispatch_ctx, "kb_returned_chunk_ids", seen)
    nothing_new = bool(ids) and ids <= seen
    seen |= ids
    return nothing_new


def _record_kb_search_audit(args: dict[str, Any], payload: dict[str, Any], dispatch_ctx: Any) -> None:
    from app.retrieval.query_priority_terms import dosage_evidence_sufficient

    audit = getattr(dispatch_ctx, "kb_search_audit", None)
    if not isinstance(audit, list):
        return
    query = str(args.get("query") or "").strip()[:200]
    error_code = str(payload.get("error_code") or "").strip()
    if payload.get("ok") is False or error_code or "error" in payload:
        audit.append({
            "query": query,
            "status": "error",
            "error": str(payload.get("error") or error_code or "检索失败，未返回错误详情"),
            **({"error_code": error_code} if error_code else {}),
            **(
                {"retrieval_status": str(payload.get("retrieval_status"))}
                if payload.get("retrieval_status")
                else {}
            ),
        })
        return
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        audit.append({
            "query": query,
            "status": "empty",
            "total": 0,
            **(
                {"retrieval_status": str(payload.get("retrieval_status"))}
                if payload.get("retrieval_status")
                else {}
            ),
        })
        return
    sufficiency = dosage_evidence_sufficient(query, results)
    audit.append(
        {
            "query": query,
            "status": "success",
            **(
                {"retrieval_status": str(payload.get("retrieval_status"))}
                if payload.get("retrieval_status")
                else {}
            ),
            **(
                {"limitations": list(payload.get("limitations") or [])}
                if payload.get("limitations")
                else {}
            ),
            "results": [
                {
                    "doc_title": str((item or {}).get("doc_title") or "").strip(),
                    "page_no": (item or {}).get("page_no"),
                }
                for item in results
                if isinstance(item, dict)
            ],
            **(
                {
                    "dosage_evidence_sufficient": bool(sufficiency),
                    "dosage_evidence_reason": (
                        "entity_and_dosage_signal_present"
                        if sufficiency
                        else "entity_or_dosage_signal_missing"
                    ),
                }
                if sufficiency is not None
                else {}
            ),
        }
    )


def display_search_skill_kb(
    _args: dict[str, Any],
    _payload: dict[str, Any] | None = None,
) -> dict[str, str]:
    query = str(_args.get('query') or '').strip()[:200]
    return {"display_title": "检索知识库" + (f"：{query}" if query else ''),
            "display_summary": "查找可引用的知识库线索"}


def display_document_rag_search(
    _args: dict[str, Any],
    payload: dict[str, Any] | None = None,
) -> dict[str, str]:
    query = str(_args.get('query') or '').strip()[:200]
    title = '检索文献依据' + (f'：{query}' if query else '')
    safe_payload = payload if isinstance(payload, dict) else {}
    retrieval_status = str(safe_payload.get("retrieval_status") or "")
    if safe_payload.get("ok") is False or retrieval_status == "failed":
        limitations = set(safe_payload.get("limitations") or [])
        return {
            "display_title": title,
            "display_summary": (
                "知识库检索超时"
                if not limitations or "retrieval_deadline_exceeded" in limitations
                else "知识库检索未完成"
            ),
        }
    if retrieval_status == "degraded":
        limitations = set(safe_payload.get("limitations") or [])
        return {
            "display_title": title,
            "display_summary": (
                "语义检索超时，已使用词法结果"
                if not limitations or "semantic_timeout_degraded" in limitations
                else "语义检索不可用，已使用词法结果"
            ),
        }
    results = safe_payload.get("results")
    tiers = {
        str(item.get("evidence_tier") or "")
        for item in results or []
        if isinstance(item, dict)
    }
    if tiers == {"source_document"}:
        summary = "找到可引用的文献原文"
    elif "source_document" in tiers and "approved_knowledge" in tiers:
        summary = "找到已审核知识与文献原文"
    elif tiers == {"approved_knowledge"}:
        summary = "找到可引用的已审核知识"
    else:
        summary = "查找可引用的知识与文献依据"
    return {"display_title": title, "display_summary": summary}


def _attach_source_receipts(
    receipt_minter: Callable[[dict[str, Any]], str | None],
    hits: list[dict[str, Any]],
    results: list[dict[str, Any]],
) -> None:
    """Mint one host receipt per hit that was actually returned to the model.

    Only returned hits are passed here, so a candidate the host retrieved but
    discarded can never become a displayable source. Identity stays host-side:
    the minter reads the host identity and delivered prefix and may hand back an opaque `source_ref` to
    expose (marker-based citation paths need one) or `None` (title-based citation
    paths do not, and then the payload the model sees stays byte-identical).
    """
    for hit, item in zip(hits, results):
        # Preserve the gateway identity/hash, but mint only the served raw span.
        served = {**hit, "text": delivered_text(item), "chunk_text": delivered_text(item)}
        source_ref = receipt_minter(served)
        if source_ref:
            item["source_ref"] = source_ref


def _table_titles(conn: Any, hits: list[dict[str, Any]]) -> dict[str, str]:
    """Caption of the table a returned table row/footnote belongs to.

    A footnote such as "表注：a…" does not say which table it annotates. The
    caption comes from the hit's own verified parse run (document IR), the same
    source the gateway hydrates table rows from. Locator only: never content,
    never a citation range. Hits whose text already carries the caption get
    nothing; a failed lookup omits the label, never the hit.
    """
    import json

    from app.services.document_ir_repository_service import load_document_ir_view

    wanted: dict[str, tuple[str, str, str]] = {}
    for hit in hits:
        ref = hit.get("source_ref")
        if isinstance(ref, str):
            try:
                ref = json.loads(ref)
            except ValueError:
                ref = None
        scope = hit.get("exact_evidence_scope")
        parse_run_id = str(
            (scope or {}).get("active_parse_run_id") or (scope or {}).get("parse_run_id") or ""
        ) if isinstance(scope, dict) else ""
        if (not isinstance(ref, dict) or not ref.get("table_id") or not parse_run_id
                or ref.get("unit_kind") == "table_caption" or not hit.get("chunk_id")):
            continue
        wanted[str(hit["chunk_id"])] = (str(hit.get("doc_id") or ""), parse_run_id, str(ref["table_id"]))
    captions: dict[tuple[str, str, str], str] = {}
    for doc_id, parse_run_id in {(d, p) for d, p, _t in wanted.values()}:
        try:
            loaded = load_document_ir_view(conn, parse_run_id, shared=True)
        except Exception:  # noqa: BLE001 - optional locator label
            continue
        if not doc_id or str(loaded.get("source_document_id") or "") != doc_id:
            continue
        for table in (loaded.get("document_ir") or {}).get("tables") or []:
            caption = "；".join(
                " ".join(str(value).split()) for value in table.get("caption") or [] if str(value).strip()
            )
            if caption:
                captions[(doc_id, parse_run_id, str(table.get("table_id") or ""))] = caption
    titles: dict[str, str] = {}
    for hit in hits:
        caption = captions.get(wanted.get(str(hit.get("chunk_id") or ""), ("", "", "")))
        if caption and caption not in str(hit.get("text") or hit.get("chunk_text") or ""):
            titles[str(hit["chunk_id"])] = caption
    return titles


def build_search_skill_kb_payload_executor(
    conn: Any,
    *,
    skill_id: str,
    bound_doc_ids: list[str],
    linearrag_trace: list[dict],
    dual_layer_scope: dict[str, list[str]] | None = None,
    receipt_minter: Callable[[dict[str, Any]], str | None] | None = None,
    actor_user_id: str = "",
    query_title_context: bool = False,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Build the `search_skill_kb` payload executor.

    `receipt_minter` is opt-in: when a caller passes one, it is handed the raw
    host hit identity and delivered raw text prefix and may
    return an opaque `source_ref` that is attached to the corresponding returned
    result. Callers that pass nothing get today's payload verbatim.
    """
    def _execute(args: dict[str, Any]) -> dict[str, Any]:
        from app.services.document_retrieval_gateway import AuthorizationContext

        query = str(args.get("query", "")).strip()
        if not query:
            return {"results": [], "total": 0}
        top_k = max(1, min(int(args.get("top_k", 5)), 20))
        persisted_run_id = str(args.get("_runtime_general_run_id") or "").strip()
        if not persisted_run_id or not str(actor_user_id or "").strip():
            return {"error": "检索失败: persisted_skill_run_identity_required"}
        authorization_context = AuthorizationContext(
            kind="user_chat" if dual_layer_scope is not None else "skill_run",
            actor_user_id=str(actor_user_id).strip(),
            persisted_run_id=None if dual_layer_scope is not None else persisted_run_id,
        )
        try:
            if dual_layer_scope is not None:
                from app.core.config import get_settings
                from app.services.document_retrieval_gateway import (
                    MAX_RETRIEVAL_DEADLINE_SECONDS,
                )
                from app.services.default_agent_query_embedding_service import (
                    embed_default_agent_query,
                )
                from app.services.document_dual_layer_rag_service import (
                    retrieve_dual_layer_candidates,
                )

                retrieval_deadline = time.monotonic() + min(
                    MAX_RETRIEVAL_DEADLINE_SECONDS,
                    max(
                        0.1,
                        float(get_settings().default_agent_kb_retrieval_deadline_seconds),
                    ),
                )
                query_embedding = embed_default_agent_query(
                    query,
                    deadline_monotonic=retrieval_deadline,
                )
                returned_candidates, retrieval_meta = retrieve_dual_layer_candidates(
                    conn,
                    query=query,
                    scope=dual_layer_scope,
                    top_k=_DEFAULT_AGENT_RERANK_LIMIT,
                    authorization_context=authorization_context,
                    deadline_monotonic=retrieval_deadline,
                    query_vector=query_embedding.vector,
                    query_embedding_status=query_embedding.status,
                    query_embedding_trace=query_embedding.trace,
                    semantic_enabled=query_embedding.vector is not None,
                    require_preloaded_reranker=True,
                    provider_recall_budget=_DEFAULT_AGENT_PROVIDER_RECALL_BUDGET,
                    candidate_pool_limit=_DEFAULT_AGENT_CANDIDATE_POOL_LIMIT,
                )
                model_visible_limit = min(
                    top_k,
                    _DEFAULT_AGENT_MODEL_VISIBLE_EVIDENCE,
                )
                returned_candidates = returned_candidates[:model_visible_limit]
                retrieval_meta = {
                    **dict(retrieval_meta),
                    "provider_recall_budget": _DEFAULT_AGENT_PROVIDER_RECALL_BUDGET,
                    "candidate_budget": _DEFAULT_AGENT_CANDIDATE_POOL_LIMIT,
                    "reranker_limit": _DEFAULT_AGENT_RERANK_LIMIT,
                    "model_visible_limit": model_visible_limit,
                    "model_visible_count": len(returned_candidates),
                }
                retrieval_status = str(
                    retrieval_meta.get("retrieval_status") or "complete"
                )
                if retrieval_status == "failed" and not returned_candidates:
                    limitations = list(retrieval_meta.get("limitations") or [])
                    deadline_failed = "retrieval_deadline_exceeded" in limitations
                    return {
                        "ok": False,
                        "error": (
                            "知识库检索超时，请稍后重新提问。"
                            if deadline_failed
                            else "语义检索不可用，且词法检索未找到可核验证据。"
                        ),
                        "error_code": (
                            "retrieval_deadline_exceeded"
                            if deadline_failed
                            else "semantic_retrieval_failed"
                        ),
                        "retrieval_status": "failed",
                        "limitations": limitations,
                        "retrieval_meta": retrieval_meta,
                    }
                results = [
                    {
                        "evidence_tier": candidate.get("evidence_tier"),
                        "review_status": candidate.get("review_status"),
                        "source_scope": candidate.get("source_scope") or (
                            "kb" if candidate.get("evidence_tier") == "approved_knowledge" else "document_source"
                        ),
                        "doc_title": candidate.get("doc_title", ""),
                        "page_no": candidate.get("page_no"),
                        **render_chunk(candidate.get("text")),
                        "score": round(float(
                            (candidate.get("retrieval_scores") or {}).get("reranker")
                            or (candidate.get("retrieval_scores") or {}).get("lexical")
                            or 0.0
                        ), 4),
                        "retrieval_mode": retrieval_meta.get("retrieval_mode"),
                        "source_chunk_id": candidate.get("source_chunk_id") or candidate.get("chunk_id"),
                        "ref_id": candidate.get("ref_id"),
                        "version_id": candidate.get("version_id"),
                        "run_id": candidate.get("run_id"),
                        "source_type": candidate.get("source_type") or "paragraph",
                        "section_path": list(candidate.get("section_path") or []),
                        "structural_ref": dict(candidate.get("structural_ref") or {}),
                        **(
                            {
                                "parent_context": {
                                    **dict(candidate["parent_context"]),
                                    "text": str(candidate["parent_context"].get("text") or "")[
                                        :_MAX_MODEL_VISIBLE_PARENT_CONTEXT_CHARS
                                    ],
                                }
                            }
                            if isinstance(candidate.get("parent_context"), dict)
                            else {}
                        ),
                        "retrieval_scores": candidate.get("retrieval_scores") or {},
                    }
                    for candidate in returned_candidates
                ]
                if receipt_minter is not None:
                    _attach_source_receipts(receipt_minter, returned_candidates, results)
                return {
                    "results": results,
                    "total": len(results),
                    "retrieval_status": retrieval_status,
                    "limitations": list(retrieval_meta.get("limitations") or []),
                    "retrieval_mode": retrieval_meta.get("retrieval_mode"),
                    "reranker_applied": bool(retrieval_meta.get("reranker_applied")),
                    "retrieval_meta": retrieval_meta,
                }
            from app.services.document_retrieval_gateway import (
                RequestedScope,
                search as search_documents,
            )

            bundle = search_documents(
                conn,
                query=query,
                authorization_context=authorization_context,
                requested_scope=RequestedScope(
                    requested_doc_ids=tuple(str(value) for value in bound_doc_ids),
                ),
                candidate_budget=min(max(1, int(top_k)), 36),
                context_token_budget=0,
                # Skill evidence uses the platform's general hybrid retrieval.
                # Medical graph entity scores can outrank rule rows with
                # reference lists; global graph flags must not select this path.
                allow_linearrag=False,
                # Figure text is identity-checked by the gateway like any other child.
                allow_figure_text=True,
                # No reranker runs on this path, so fusion decides the final
                # top_k. Raw-score addition let near-tied lexical scores hand
                # the order to the semantic score and dropped the lexical best
                # hit (a verbatim clause query lost its clause); fuse by rank.
                rank_only_fusion=True,
                **({"query_title_context": True} if query_title_context else {}),
            )
            # Retrieval may use the caller's larger recall budget, but the
            # tool payload is model-facing and must stay within the frozen
            # evidence budget.  Slice the raw hits before rendering, receipt
            # minting, and evidence-token minting so discarded candidates can
            # never become model-visible evidence by a downstream side path.
            model_visible_limit = min(top_k, _MAX_MODEL_VISIBLE_EVIDENCE)
            hits = list(bundle.candidates)[:model_visible_limit]
            if query_title_context:
                from app.services.document_retrieval_gateway import named_topic_reserves
                anchors = named_topic_reserves(list(bundle.candidates), limit=min(2, model_visible_limit))
                anchor_ids = {h.get('chunk_id') or h.get('source_chunk_id') for h in anchors}
                hits = [*anchors, *[h for h in bundle.candidates
                    if (h.get('chunk_id') or h.get('source_chunk_id')) not in anchor_ids]][:model_visible_limit]
            retrieval_status = str(
                bundle.receipt.get("retrieval_status") or "complete"
            )
            if retrieval_status == "failed" and not hits:
                return {
                    "ok": False,
                    "error": "知识库检索超时，请稍后重新提问。",
                    "error_code": "retrieval_deadline_exceeded",
                    "retrieval_status": "failed",
                    "retrieval_trace": bundle.trace,
                    "retrieval_receipt": bundle.receipt,
                    "limitations": list(bundle.limitations),
                }

            table_titles = _table_titles(conn, hits)
            results = [
                {
                    "doc_title": hit.get("doc_title", ""),
                    "page_no": hit.get("page_no"),
                    **render_chunk(hit.get("text") or hit.get("chunk_text")),
                    "score": round(float(hit.get("retrieval_score", 0.0)), 4),
                    "retrieval_mode": (bundle.trace.get("provider") or {}).get("provider"),
                    "source_chunk_id": hit.get("source_chunk_id") or hit.get("chunk_id"),
                    "ref_id": hit.get("ref_id"),
                    "version_id": hit.get("version_id"),
                    "source_type": hit.get("source_type") or "paragraph",
                    **figure_text_notice(hit),
                    # Locator context only: kept outside `content`, so receipts,
                    # evidence tokens and delivered windows never cover it.
                    "section_path": list(hit.get('section_path') or hit.get('section_path_json') or []),
                    **({"table_title": table_titles[hit.get("chunk_id")]}
                       if hit.get("chunk_id") in table_titles else {}),
                    **({"named_document_topic_anchor": bool(hit.get('named_document_topic_anchor')),
                        "document_id": hit.get('doc_id')}
                       if query_title_context else {}),
                    "retrieval_scores": {
                        "lexical": round(float(hit.get("_lexical_score", 0.0)), 6),
                        "semantic": round(float(hit.get("_semantic_score", 0.0)), 6),
                        "rrf": round(float(hit.get("_rrf_score", 0.0)), 6),
                    },
                }
                for hit in hits
            ]
            if receipt_minter is not None:
                _attach_source_receipts(receipt_minter, hits, results)
            return {
                "results": results,
                "total": len(results),
                "retrieval_status": retrieval_status,
                "retrieval_mode": (bundle.trace.get("provider") or {}).get("provider"),
                "retrieval_trace": bundle.trace,
                "retrieval_receipt": bundle.receipt,
                "limitations": list(bundle.limitations),
            }
        except Exception as exc:  # noqa: BLE001
            return {"error": f"检索失败: {type(exc).__name__}: {exc}",
                    "error_code": "retrieval_exception"}

    return _execute
