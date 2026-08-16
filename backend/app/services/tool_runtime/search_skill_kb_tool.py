from __future__ import annotations

import time
from typing import Any, Callable

from app.core.config import get_settings
from app.core.database import fetch_all
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger, quote_hash
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult


SEARCH_SKILL_KB_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_skill_kb",
        "description": "搜索技能绑定的知识库文档，用于检索运行时所需的依据条款。",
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

_MAX_SEARCHES_PER_RUN = 3
_MAX_MODEL_VISIBLE_EVIDENCE = 12
_V2_CONTRACT_VERSION = "default_agent_kb_decision_v2"
_V2_TERMINAL_REASON = "default_agent_kb_v2"


def redact_search_skill_kb_trace_payload(payload: dict[str, Any]) -> dict[str, Any]:
    redacted = dict(payload or {})
    results = redacted.get("results")
    if isinstance(results, list):
        redacted_results = []
        for item in results:
            if isinstance(item, dict) and isinstance(item.get("content"), str):
                item = {**item, "content": {"chars": len(item["content"])}}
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


def _v2_error_terminal(
    *,
    decision_status: str,
    error_kind: str,
    payload: dict[str, Any] | None = None,
    tool_started: float | None = None,
) -> dict[str, Any]:
    kind = (
        decision_status
        if decision_status in {"schema_invalid", "model_error", "contract_invalid"}
        else "contract_invalid"
    )
    timings = dict((payload or {}).get("timings_ms") or {})
    timings.setdefault("hybrid_retrieval_total", 0)
    timings.setdefault("fast_answerability", 0)
    timings.setdefault("rerank", 0)
    timings.setdefault("deep_answerability", 0)
    timings.setdefault("host_validation_and_render", 0)
    timings["tool_total"] = (
        int((time.monotonic() - tool_started) * 1000)
        if tool_started is not None
        else int(timings.get("tool_total") or 0)
    )
    trace_step = {
        "step": "default_agent_kb_grounding_v2_finalize",
        "contract_version": _V2_CONTRACT_VERSION,
        "decision_status": kind,
        "answerability": None,
        "retrieval_path": (payload or {}).get("retrieval_path") or "fast",
        "resolved_claims": [],
        "unresolved_claims": [],
        "conflict_scope": (payload or {}).get("conflict_scope") or "fast_checked_candidates",
        "checked_candidate_ids": list((payload or {}).get("checked_candidate_ids") or []),
        "fast_checked_candidate_ids": list(
            (payload or {}).get("fast_checked_candidate_ids") or []
        ),
        "deep_checked_candidate_ids": list(
            (payload or {}).get("deep_checked_candidate_ids") or []
        ),
        "checked_candidate_count": int((payload or {}).get("checked_candidate_count") or 0),
        "omitted_candidate_count": int((payload or {}).get("omitted_candidate_count") or 0),
        "corpus_conflict_exhaustive": False,
        "retrieval_meta": dict((payload or {}).get("retrieval_meta") or {}),
        "timings_ms": timings,
        "audit": dict((payload or {}).get("audit") or {}),
        "validation_error_kind": error_kind,
    }
    return {
        "ok": False,
        "terminal": True,
        "terminal_reason": _V2_TERMINAL_REASON,
        "status": "failed",
        "output": "本轮证据判定失败。",
        "error": f"default_agent_kb_v2_{kind}",
        "decision_status": kind,
        "answerability": None,
        "trace_step": trace_step,
        "results": [],
        "total": 0,
        "timings_ms": timings,
    }


def _v2_citation_line(citation: dict[str, Any]) -> str:
    title = str(citation.get("doc_title") or "").strip() or "未命名文档"
    page_no = citation.get("page_no")
    if page_no in (None, ""):
        return f"依据：《{title}》。"
    return f"依据：《{title}》第 {page_no} 页。"


def _render_v2_output(
    *,
    answerability: str,
    resolved_claims: list[dict[str, Any]],
    unresolved_claims: list[dict[str, Any]],
    clarifying_question: str,
    conflict_evidence: list[dict[str, Any]],
    checked_candidate_count: int,
    omitted_candidate_count: int,
    semantic_degraded: bool = False,
) -> str:
    if answerability == "needs_clarification":
        return clarifying_question.strip()
    if answerability == "none":
        if semantic_degraded:
            return (
                "语义检索本轮不可用，已降级为关键词检索；"
                "当前可读正式 KB/文档上下文未找到直接证据。"
            )
        return "当前可读正式 KB/文档上下文未找到直接证据。"
    if answerability == "conflict":
        lines = ["本次实际检查的候选证据中存在冲突，不能据此输出单一结论。"]
        for item in conflict_evidence:
            lines.append(f"- {item['exact_quote']}")
            lines.append(f"  {_v2_citation_line(item)}")
        lines.append(
            f"本结论仅覆盖本轮实际检查的 {checked_candidate_count} 条候选；"
            f"另有 {omitted_candidate_count} 条候选未做本轮语义冲突判断，"
            "不代表已经排除全库冲突。"
        )
        return "\n".join(lines)

    lines: list[str] = []
    for claim in resolved_claims:
        lines.append(f"- {claim['text']}")
        for citation in claim.get("citations") or []:
            lines.append(f"  {_v2_citation_line(citation)}")
    if answerability == "partial":
        lines.append("")
        lines.append("本轮正式 KB/文档上下文尚未覆盖：")
        reason_labels = {
            "not_found": "未找到直接证据",
            "needs_clarification": "需要补充信息",
            "conflict": "候选证据存在冲突",
        }
        for item in unresolved_claims:
            reason = reason_labels.get(str(item.get("reason") or ""), "未覆盖")
            lines.append(f"- {item.get('text') or '未明确子问题'}（{reason}）")
        if semantic_degraded:
            lines.extend([
                "",
                "注：语义检索本轮不可用，其余召回已降级为关键词检索。",
            ])
    return "\n".join(lines).strip()


def _finalize_v2_grounding_payload(
    *,
    args: dict[str, Any],
    payload: dict[str, Any],
    dispatch_ctx: Any,
    tool_started: float,
) -> dict[str, Any]:
    from app.services.document_dual_layer_rag_service import canonicalize_extractive_text

    decision_status = str(payload.get("decision_status") or "")
    if decision_status != "ok":
        return _v2_error_terminal(
            decision_status=decision_status,
            error_kind=str(
                (payload.get("audit") or {}).get("validation_error_kind")
                or decision_status
                or "missing_decision_status"
            ),
            payload=payload,
            tool_started=tool_started,
        )

    host_started = time.monotonic()
    candidate_by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in (payload.get("candidate_records") or [])
        if isinstance(candidate, dict) and str(candidate.get("candidate_id") or "")
    }
    resolved = list(payload.get("resolved_claims") or [])
    validated: list[dict[str, Any]] = []
    try:
        for claim in resolved:
            question_unit_id = str(
                (claim or {}).get("question_unit_id") or ""
            ).strip()
            if not question_unit_id:
                raise ValueError("question_unit_id_required")
            claim_text = str((claim or {}).get("text") or "")
            normalized_claim = canonicalize_extractive_text(claim_text)
            if not normalized_claim:
                raise ValueError("empty_claim")
            validated_supports: list[tuple[dict[str, Any], dict[str, Any]]] = []
            supports = list((claim or {}).get("supports") or [])
            if len(supports) != 1:
                raise ValueError("claim_requires_one_support")
            for support in supports:
                candidate_id = str((support or {}).get("candidate_id") or "")
                candidate = candidate_by_id.get(candidate_id)
                if candidate is None:
                    raise ValueError("unknown_candidate_id")
                exact_quote = str((support or {}).get("exact_quote") or "")
                normalized_quote = canonicalize_extractive_text(exact_quote)
                normalized_candidate = canonicalize_extractive_text(
                    str(candidate.get("text") or "")[:1600]
                )
                if not normalized_quote or normalized_quote not in normalized_candidate:
                    raise ValueError("exact_quote_not_in_candidate")
                if normalized_claim != normalized_quote:
                    raise ValueError("claim_quote_mismatch")
                validated_supports.append((support, candidate))
            validated.append({
                "question_unit_id": question_unit_id,
                "text": claim_text,
                "supports": validated_supports,
            })
    except ValueError as exc:
        return _v2_error_terminal(
            decision_status="contract_invalid",
            error_kind=str(exc),
            payload=payload,
            tool_started=tool_started,
        )

    ledger = getattr(dispatch_ctx, "evidence_ledger", None)
    if resolved and not isinstance(ledger, EvidenceTokenLedger):
        return _v2_error_terminal(
            decision_status="contract_invalid",
            error_kind="evidence_ledger_unavailable",
            payload=payload,
            tool_started=tool_started,
        )

    query = str(
        payload.get("evidence_query")
        or args.get("query")
        or ""
    ).strip()
    finalized_claims: list[dict[str, Any]] = []
    result_previews: list[dict[str, Any]] = []
    result_index = 0
    for claim in validated:
        citations: list[dict[str, Any]] = []
        for support, candidate in claim["supports"]:
            exact_quote = str(support.get("exact_quote") or "")
            token = ledger.mint(
                tool_name="search_skill_kb",
                query=query,
                result_index=result_index,
                doc_title=str(candidate.get("doc_title") or ""),
                page_no=candidate.get("page_no"),
                quote_text=exact_quote,
                ref_id=str(candidate.get("ref_id") or "").strip() or None,
                source_chunk_id=str(
                    candidate.get("source_chunk_id")
                    or candidate.get("chunk_id")
                    or ""
                ).strip() or None,
                retrieval_score=(
                    (candidate.get("retrieval_scores") or {}).get("reranker")
                    or (candidate.get("retrieval_scores") or {}).get("hybrid")
                ),
            )
            citation = {
                "candidate_id": str(candidate.get("candidate_id") or ""),
                "exact_quote": exact_quote,
                "evidence_token_id": token.token_id,
                "quote_hash": token.quote_hash,
                "doc_title": str(candidate.get("doc_title") or ""),
                "page_no": candidate.get("page_no"),
                "source_chunk_id": str(
                    candidate.get("source_chunk_id")
                    or candidate.get("chunk_id")
                    or ""
                ),
            }
            citations.append(citation)
            result_previews.append({
                "candidate_id": citation["candidate_id"],
                "evidence_tier": candidate.get("evidence_tier"),
                "source_scope": candidate.get("source_scope"),
                "doc_title": citation["doc_title"],
                "page_no": citation["page_no"],
                "content": exact_quote[:800],
                "source_chunk_id": citation["source_chunk_id"],
                "evidence_token_id": token.token_id,
                "quote_hash": token.quote_hash,
                "retrieval_scores": candidate.get("retrieval_scores") or {},
            })
            result_index += 1
        finalized_claims.append({
            "question_unit_id": claim["question_unit_id"],
            "text": claim["text"],
            "citations": citations,
        })

    conflict_evidence: list[dict[str, Any]] = []
    if payload.get("answerability") == "conflict":
        for candidate in (payload.get("conflict_candidates") or [])[:12]:
            exact_quote = str((candidate or {}).get("text") or "")[:360].strip()
            if not exact_quote:
                continue
            conflict_evidence.append({
                "candidate_id": str((candidate or {}).get("candidate_id") or ""),
                "exact_quote": exact_quote,
                "quote_hash": quote_hash(exact_quote),
                "doc_title": str((candidate or {}).get("doc_title") or ""),
                "page_no": (candidate or {}).get("page_no"),
                "source_chunk_id": str(
                    (candidate or {}).get("source_chunk_id")
                    or (candidate or {}).get("chunk_id")
                    or ""
                ),
            })

    answerability = str(payload.get("answerability") or "")
    output = _render_v2_output(
        answerability=answerability,
        resolved_claims=finalized_claims,
        unresolved_claims=list(payload.get("unresolved_claims") or []),
        clarifying_question=str(payload.get("clarifying_question") or ""),
        conflict_evidence=conflict_evidence,
        checked_candidate_count=int(payload.get("checked_candidate_count") or 0),
        omitted_candidate_count=int(payload.get("omitted_candidate_count") or 0),
        semantic_degraded=bool(
            (payload.get("retrieval_meta") or {}).get("semantic_degraded")
        ),
    )
    if not output:
        return _v2_error_terminal(
            decision_status="contract_invalid",
            error_kind="empty_terminal_output",
            payload=payload,
            tool_started=tool_started,
        )

    timings = dict(payload.get("timings_ms") or {})
    timings["host_validation_and_render"] = int(
        (time.monotonic() - host_started) * 1000
    )
    timings["tool_total"] = int((time.monotonic() - tool_started) * 1000)
    trace_step = {
        "step": "default_agent_kb_grounding_v2_finalize",
        "contract_version": _V2_CONTRACT_VERSION,
        "decision_status": "ok",
        "answerability": answerability,
        "retrieval_path": payload.get("retrieval_path") or "fast",
        "resolved_claims": finalized_claims,
        "unresolved_claims": list(payload.get("unresolved_claims") or []),
        "conflict_evidence": conflict_evidence,
        "conflict_scope": payload.get("conflict_scope") or "fast_checked_candidates",
        "checked_candidate_ids": list(payload.get("checked_candidate_ids") or []),
        "fast_checked_candidate_ids": list(
            payload.get("fast_checked_candidate_ids") or []
        ),
        "deep_checked_candidate_ids": list(
            payload.get("deep_checked_candidate_ids") or []
        ),
        "checked_candidate_count": int(payload.get("checked_candidate_count") or 0),
        "omitted_candidate_count": int(payload.get("omitted_candidate_count") or 0),
        "corpus_conflict_exhaustive": False,
        "retrieval_meta": dict(payload.get("retrieval_meta") or {}),
        "timings_ms": timings,
        "audit": dict(payload.get("audit") or {}),
    }
    return {
        "ok": True,
        "terminal": True,
        "terminal_reason": _V2_TERMINAL_REASON,
        "status": "success",
        "output": output,
        "error": "",
        "contract_version": _V2_CONTRACT_VERSION,
        "decision_status": "ok",
        "answerability": answerability,
        "resolved_claims": finalized_claims,
        "unresolved_claims": list(payload.get("unresolved_claims") or []),
        "trace_step": trace_step,
        "results": result_previews,
        "total": len(result_previews),
        "retrieval_mode": payload.get("retrieval_mode"),
        "reranker_applied": bool(payload.get("reranker_applied")),
        "timings_ms": timings,
    }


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
    answer_question: str | None = None,
    receipt_minter: Callable[[dict[str, Any]], str | None] | None = None,
) -> ToolBuilder | None:
    """Build the tool-runtime `search_skill_kb` tool.

    `receipt_minter` is opt-in and forwarded to the payload executor: it sees the
    raw host hits that were returned and may mint grounding receipts for them.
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
        answer_question=answer_question,
        receipt_minter=receipt_minter,
        actor_user_id=user_id,
    )
    search_count = 0
    direct_answer_found = False
    v2_enabled = bool(
        dual_layer_scope is not None
        and getattr(get_settings(), "feature_default_agent_kb_grounding_v2", False)
    )

    def _dispatch(
        args: dict[str, Any],
        dispatch_ctx: Any,
        run_ctx: Any,
    ) -> ToolDispatchResult:
        nonlocal direct_answer_found, search_count
        if v2_enabled and search_count >= 1:
            return ToolDispatchResult(
                _v2_error_terminal(
                    decision_status="contract_invalid",
                    error_kind="search_limit_reached",
                )
            )
        if dual_layer_scope is not None and direct_answer_found:
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": "当前用户问题已经有直接文献依据，请使用上一条检索结果作答，不要继续检索。",
                    "direct_answer_already_found": True,
                }
            )
        if search_count >= _MAX_SEARCHES_PER_RUN:
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": (
                        "本轮知识库检索已达到 3 次上限。请使用已有检索结果直接作答，"
                        "不要继续调用 search_skill_kb。"
                    ),
                    "search_limit_reached": True,
                }
            )
        search_count += 1
        tool_started = time.monotonic()
        execution_args = dict(args)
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
        if payload.get("contract_version") == _V2_CONTRACT_VERSION:
            payload = _finalize_v2_grounding_payload(
                args=args,
                payload=payload,
                dispatch_ctx=dispatch_ctx,
                tool_started=tool_started,
            )
        _record_kb_search_audit(args, payload, dispatch_ctx)
        if dual_layer_scope is not None and dispatch_ctx is not None:
            outcomes = getattr(dispatch_ctx, "default_agent_document_rag_outcomes", None)
            if not isinstance(outcomes, list):
                outcomes = []
                setattr(dispatch_ctx, "default_agent_document_rag_outcomes", outcomes)
            outcomes.append(
                {
                    "answerability": payload.get("answerability"),
                    "answer_text": payload.get("answer_text"),
                    "missing_information": payload.get("missing_information"),
                    "evidence_tier": payload.get("evidence_tier"),
                    "results": list(payload.get("results") or []),
                }
            )
        if dual_layer_scope is not None and payload.get("answerability") == "direct":
            direct_answer_found = True
        if payload.get("terminal_reason") == _V2_TERMINAL_REASON:
            return ToolDispatchResult(payload)
        if "error" in payload:
            return ToolDispatchResult({"ok": False, **payload})
        ledger = getattr(dispatch_ctx, "evidence_ledger", None)
        results = payload.get("results")
        if isinstance(ledger, EvidenceTokenLedger) and isinstance(results, list):
            query = str(args.get("query", "")).strip()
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
        return ToolDispatchResult({"ok": True, **payload})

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


def _record_kb_search_audit(args: dict[str, Any], payload: dict[str, Any], dispatch_ctx: Any) -> None:
    audit = getattr(dispatch_ctx, "kb_search_audit", None)
    if not isinstance(audit, list):
        return
    query = str(args.get("query") or "").strip()[:200]
    if "error" in payload:
        audit.append({"query": query, "status": "error", "error": "search_error"})
        return
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        audit.append({"query": query, "status": "empty", "total": 0})
        return
    audit.append(
        {
            "query": query,
            "status": "success",
            "results": [
                {
                    "doc_title": str((item or {}).get("doc_title") or "").strip(),
                    "page_no": (item or {}).get("page_no"),
                }
                for item in results
                if isinstance(item, dict)
            ],
        }
    )


def display_search_skill_kb(
    _args: dict[str, Any],
    _payload: dict[str, Any] | None = None,
) -> dict[str, str]:
    return {"display_title": "检索知识库", "display_summary": "查找可引用的知识库线索"}


def display_document_rag_search(
    _args: dict[str, Any],
    payload: dict[str, Any] | None = None,
) -> dict[str, str]:
    results = (payload or {}).get("results") if isinstance(payload, dict) else None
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
    return {"display_title": "检索文献依据", "display_summary": summary}


def _attach_source_receipts(
    receipt_minter: Callable[[dict[str, Any]], str | None],
    hits: list[dict[str, Any]],
    results: list[dict[str, Any]],
) -> None:
    """Mint one host receipt per hit that was actually returned to the model.

    Only returned hits are passed here, so a candidate the host retrieved but
    discarded can never become a displayable source. Identity stays host-side:
    the minter reads the raw hit and may hand back an opaque `source_ref` to
    expose (marker-based citation paths need one) or `None` (title-based citation
    paths do not, and then the payload the model sees stays byte-identical).
    """
    for hit, item in zip(hits, results):
        source_ref = receipt_minter(hit)
        if source_ref:
            item["source_ref"] = source_ref


def build_search_skill_kb_payload_executor(
    conn: Any,
    *,
    skill_id: str,
    bound_doc_ids: list[str],
    linearrag_trace: list[dict],
    dual_layer_scope: dict[str, list[str]] | None = None,
    answer_question: str | None = None,
    receipt_minter: Callable[[dict[str, Any]], str | None] | None = None,
    actor_user_id: str = "",
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Build the `search_skill_kb` payload executor.

    `receipt_minter` is opt-in: when a caller passes one, it is handed the raw
    host hit (doc_id / chunk_id / text — none of which the model may see) and may
    return an opaque `source_ref` that is attached to the corresponding returned
    result. Callers that pass nothing get today's payload verbatim.
    """
    def _execute(args: dict[str, Any]) -> dict[str, Any]:
        from app.core.config import get_settings as _gs
        from app.services.document_retrieval_gateway import AuthorizationContext

        query = str(args.get("query", "")).strip()
        if not query:
            return {"results": [], "total": 0}
        top_k = max(1, min(int(args.get("top_k", 5)), 20))
        persisted_run_id = str(args.get("_runtime_general_run_id") or "").strip()
        if not persisted_run_id or not str(actor_user_id or "").strip():
            return {"error": "检索失败: persisted_skill_run_identity_required"}
        authorization_context = AuthorizationContext(
            kind="skill_run",
            actor_user_id=str(actor_user_id).strip(),
            persisted_run_id=persisted_run_id,
        )
        try:
            if dual_layer_scope is not None:
                from app.services.document_dual_layer_rag_service import run_dual_layer_rag
                # v2 is a bounded, read-only user-query path. Index repair is
                # owned by backend startup or the explicit admin repair API.
                # Legacy keeps its compatibility behavior until the flag is
                # retired separately.
                if not getattr(
                    _gs(),
                    "feature_default_agent_kb_grounding_v2",
                    False,
                ):
                    from app.services.document_retrieval_gateway import (
                        RequestedScope,
                        authorize_document_source_index_runs,
                    )
                    from app.services.document_source_retrieval_service import (
                        ensure_document_source_indexes,
                    )

                    requested_source_run_ids = list(
                        dict.fromkeys(
                            str(value or "").strip()
                            for value in dual_layer_scope.get(
                                "document_source_run_ids"
                            ) or []
                            if str(value or "").strip()
                        )
                    )
                    if requested_source_run_ids:
                        requested_doc_ids = tuple(
                            dict.fromkeys(
                                str(value or "").strip()
                                for value in [
                                    *(dual_layer_scope.get(
                                        "ordinary_kb_doc_ids"
                                    ) or []),
                                    *(dual_layer_scope.get(
                                        "distilled_kb_doc_ids"
                                    ) or []),
                                ]
                                if str(value or "").strip()
                            )
                        )
                        authorized_source_run_ids = (
                            authorize_document_source_index_runs(
                                conn,
                                authorization_context=authorization_context,
                                requested_scope=RequestedScope(
                                    requested_doc_ids=requested_doc_ids,
                                    document_source_run_ids=tuple(
                                        requested_source_run_ids
                                    ),
                                ),
                            )
                        )
                        ensure_document_source_indexes(
                            list(authorized_source_run_ids)
                        )

                outcome = run_dual_layer_rag(
                    conn,
                    question=str(answer_question or query),
                    retrieval_query=query,
                    scope=dual_layer_scope,
                    top_k=max(8, top_k * 2),
                    general_run_id=str(
                        args.get("_runtime_general_run_id") or ""
                    ).strip() or None,
                    authorization_context=authorization_context,
                )
                if outcome.get("contract_version") == _V2_CONTRACT_VERSION:
                    # v2 is a terminal, evidence-token contract with its own
                    # host validation; it is deliberately left untouched here.
                    return outcome
                returned_candidates = (outcome.get("selected_candidates") or [])[
                    : min(top_k, _MAX_MODEL_VISIBLE_EVIDENCE)
                ]
                results = [
                    {
                        "evidence_tier": candidate.get("evidence_tier"),
                        "review_status": candidate.get("review_status"),
                        "source_scope": candidate.get("source_scope") or (
                            "kb" if candidate.get("evidence_tier") == "approved_knowledge" else "document_source"
                        ),
                        "doc_title": candidate.get("doc_title", ""),
                        "page_no": candidate.get("page_no"),
                        "content": str(candidate.get("text") or "")[:800],
                        "score": round(float((candidate.get("retrieval_scores") or {}).get("reranker") or 0.0), 4),
                        "retrieval_mode": outcome.get("retrieval_mode"),
                        "source_chunk_id": candidate.get("source_chunk_id") or candidate.get("chunk_id"),
                        "ref_id": candidate.get("ref_id"),
                        "version_id": candidate.get("version_id"),
                        "run_id": candidate.get("run_id"),
                        "source_type": candidate.get("source_type") or "paragraph",
                        "retrieval_scores": candidate.get("retrieval_scores") or {},
                    }
                    for candidate in returned_candidates
                ]
                if receipt_minter is not None:
                    _attach_source_receipts(receipt_minter, returned_candidates, results)
                return {
                    "answerability": outcome.get("answerability"),
                    "answer_text": outcome.get("answer_text"),
                    "clarifying_question": outcome.get("clarifying_question"),
                    "missing_information": outcome.get("missing_information"),
                    "evidence_tier": outcome.get("evidence_tier"),
                    "results": results,
                    "total": len(results),
                    "retrieval_mode": outcome.get("retrieval_mode"),
                    "reranker_applied": bool(outcome.get("reranker_applied")),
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
            )
            # Retrieval may use the caller's larger recall budget, but the
            # tool payload is model-facing and must stay within the frozen
            # evidence budget.  Slice the raw hits before rendering, receipt
            # minting, and evidence-token minting so discarded candidates can
            # never become model-visible evidence by a downstream side path.
            model_visible_limit = min(top_k, _MAX_MODEL_VISIBLE_EVIDENCE)
            hits = list(bundle.candidates)[:model_visible_limit]

            results = [
                {
                    "doc_title": hit.get("doc_title", ""),
                    "page_no": hit.get("page_no"),
                    "content": (hit.get("text") or hit.get("chunk_text") or "")[:500],
                    "score": round(float(hit.get("retrieval_score", 0.0)), 4),
                    "retrieval_mode": (bundle.trace.get("provider") or {}).get("provider"),
                    "source_chunk_id": hit.get("source_chunk_id") or hit.get("chunk_id"),
                    "ref_id": hit.get("ref_id"),
                    "version_id": hit.get("version_id"),
                    "source_type": hit.get("source_type") or "paragraph",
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
                "retrieval_mode": (bundle.trace.get("provider") or {}).get("provider"),
                "retrieval_trace": bundle.trace,
                "retrieval_receipt": bundle.receipt,
                "limitations": list(bundle.limitations),
            }
        except Exception as exc:  # noqa: BLE001
            return {"error": f"检索失败: {exc}"}

    return _execute
