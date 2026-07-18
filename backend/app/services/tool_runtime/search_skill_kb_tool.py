from __future__ import annotations

import re
from typing import Any, Callable

from app.core.database import fetch_all
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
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

_GROUNDING_QUERY_REWRITES = (
    ("妊娠期", "妊娠"),
    ("孕期", "妊娠"),
    ("核心原则", " "),
    ("基本原则", " "),
    ("核心", " "),
    ("原则", " "),
    ("服用", " "),
    ("的", " "),
)

_PREGNANCY_QUERY_TERMS = ("孕期", "妊娠", "孕妇", "育龄妇女", "计划妊娠")
_MAX_SEARCHES_PER_RUN = 3
_TABLE_RANGE_RE = re.compile(
    r"(?:表|table)\s*(\d+)\s*(?:至|到|[-–—~～])\s*(?:表|table)?\s*(\d+)",
    re.IGNORECASE,
)
_TABLE_NUMBER_RE = re.compile(r"(?:表|table)\s*(\d+)", re.IGNORECASE)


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


def _focused_grounding_query(query: str) -> str:
    text = str(query or "")
    for old, new in _GROUNDING_QUERY_REWRITES:
        text = text.replace(old, new)
    return " ".join(text.split())


def _grounding_query_variants(query: str) -> list[str]:
    focused = _focused_grounding_query(query)
    variants = [focused] if focused else []
    source = str(query or "")
    if any(term in source for term in _PREGNANCY_QUERY_TERMS):
        expanded = " ".join(f"{focused} 孕妇 育龄妇女".split())
        if expanded and expanded not in variants:
            variants.append(expanded)
    return variants


def _requested_table_numbers(query: str) -> list[int]:
    requested: set[int] = set()
    text = str(query or "")
    for start_text, end_text in _TABLE_RANGE_RE.findall(text):
        start = int(start_text)
        end = int(end_text)
        if 0 < start <= end <= 50:
            requested.update(range(start, end + 1))
    requested.update(
        int(value)
        for value in _TABLE_NUMBER_RE.findall(text)
        if 0 < int(value) <= 50
    )
    return sorted(requested)


def _canonical_title_key(value: Any) -> str:
    text = str(value or "").strip().rsplit("/", 1)[-1]
    text = re.sub(r"\.(?:pdf|md|docx?|txt)$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^【[^】]+】", "", text)
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text.lower())


def _table_inventory_rescue(
    conn: Any,
    *,
    query: str,
    bound_doc_ids: list[str],
    top_k: int,
) -> list[dict[str, Any]]:
    requested_numbers = _requested_table_numbers(query)
    if not requested_numbers:
        return []
    rows = fetch_all(
        conn,
        """
        SELECT chunk_id, source_scope, run_id, doc_id, doc_title, doc_version,
               page_no, paragraph_id, chunk_text
        FROM retrieval_chunks
        WHERE source_scope = 'kb'
          AND doc_id = ANY(%s)
          AND lifecycle_status = 'active'
          AND is_searchable IS TRUE
          AND paragraph_id LIKE 'table:%%:index'
        ORDER BY doc_title, page_no, chunk_id
        """,
        (bound_doc_ids,),
    )
    query_key = _canonical_title_key(query)
    matching_rows = [
        row
        for row in rows
        if len(_canonical_title_key(row.get("doc_title"))) >= 6
        and _canonical_title_key(row.get("doc_title")) in query_key
    ]
    if not matching_rows:
        return []

    by_number: dict[int, dict[str, Any]] = {}
    for row in matching_rows:
        text = str(row.get("chunk_text") or "")
        match = _TABLE_NUMBER_RE.search(text)
        if not match:
            continue
        table_number = int(match.group(1))
        if table_number not in by_number:
            by_number[table_number] = row

    ordered_numbers = [
        *[number for number in requested_numbers if number in by_number],
        *[number for number in sorted(by_number) if number not in requested_numbers],
    ]
    selected = [
        {
            **by_number[table_number],
            "text": str(by_number[table_number].get("chunk_text") or ""),
            "retrieval_score": 1.0,
            "_lexical_score": 1.0,
            "_semantic_score": 0.0,
            "_rrf_score": 0.0,
            "_retrieval_mode": "lexical_only",
        }
        for table_number in ordered_numbers
    ][:top_k]
    if not selected:
        return []
    from app.retrieval.pg_qdrant_stack import enrich_kb_search_hits

    return enrich_kb_search_hits(conn, selected)


def _grounded_lexical_rescue(
    conn: Any,
    *,
    query: str,
    bound_doc_ids: list[str],
    top_k: int,
) -> list[dict[str, Any]]:
    from app.retrieval.pg_fts import search_retrieval_chunks_fts
    from app.retrieval.pg_qdrant_stack import enrich_kb_search_hits
    from app.services.knowledge_item_service import (
        analyze_source_grounding_text,
        score_source_grounding_text,
    )

    ranked_variants: list[list[dict[str, Any]]] = []
    table_query = "表" in str(query or "").lower() or "table" in str(query or "").lower()
    for variant in _grounding_query_variants(query):
        analysis = analyze_source_grounding_text(variant)
        if len([term for term in analysis.terms if term.clinical_anchor]) < 2:
            continue
        candidates = search_retrieval_chunks_fts(
            analysis.normalized_text,
            source_scope="kb",
            doc_ids=bound_doc_ids,
            limit=min(max(top_k * 10, 40), 200),
            require_searchable=True,
        )
        ranked: list[tuple[float, int, bool, float, dict[str, Any]]] = []
        for candidate in candidates:
            if not table_query and str(candidate.get("paragraph_id") or "").endswith(":index"):
                continue
            details = score_source_grounding_text(
                analysis,
                f"{candidate.get('doc_title') or ''}\n{candidate.get('text') or ''}",
                coverage_floor=0.50,
            )
            if details.get("admitted") is not True:
                continue
            ranked.append(
                (
                    float(details.get("coverage") or 0.0),
                    len(details.get("matched_anchors") or []),
                    bool(details.get("exact_phrase")),
                    float(candidate.get("_lexical_score") or 0.0),
                    candidate,
                )
            )
        ranked.sort(
            key=lambda row: (
                -row[0],
                -row[1],
                not row[2],
                -row[3],
                str(row[4].get("chunk_id") or ""),
            )
        )
        ranked_variants.append(
            [
                {
                    **candidate,
                    "retrieval_score": min(
                        1.0,
                        coverage + min(anchor_count, 4) * 0.03 + (0.03 if exact_phrase else 0.0),
                    ),
                    "_lexical_score": lexical_score,
                    "_semantic_score": 0.0,
                    "_rrf_score": 0.0,
                    "_retrieval_mode": "lexical_only",
                }
                for coverage, anchor_count, exact_phrase, lexical_score, candidate in ranked
            ]
        )

    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    row_index = 0
    while len(selected) < top_k and any(row_index < len(items) for items in ranked_variants):
        for items in ranked_variants:
            if row_index >= len(items):
                continue
            candidate = items[row_index]
            chunk_id = str(candidate.get("chunk_id") or "")
            if chunk_id and chunk_id not in seen:
                seen.add(chunk_id)
                selected.append(candidate)
                if len(selected) >= top_k:
                    break
        row_index += 1
    return enrich_kb_search_hits(conn, selected) if selected else []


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
    answer_question: str | None = None,
) -> ToolBuilder | None:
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
    )
    search_count = 0
    direct_answer_found = False

    def _dispatch(args: dict[str, Any], dispatch_ctx: Any) -> ToolDispatchResult:
        nonlocal direct_answer_found, search_count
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
        payload = execute(args)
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
        build_executor=lambda _run_ctx, dispatch_ctx: (
            lambda args: _dispatch(args, dispatch_ctx)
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


def build_search_skill_kb_payload_executor(
    conn: Any,
    *,
    skill_id: str,
    bound_doc_ids: list[str],
    linearrag_trace: list[dict],
    dual_layer_scope: dict[str, list[str]] | None = None,
    answer_question: str | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def _execute(args: dict[str, Any]) -> dict[str, Any]:
        from app.core.config import get_settings as _gs
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid, search_kb_linearrag_with_meta
        from app.services.linearrag_mode import get_linearrag_general_mode

        query = str(args.get("query", "")).strip()
        if not query:
            return {"results": [], "total": 0}
        top_k = max(1, min(int(args.get("top_k", 5)), 20))
        try:
            if dual_layer_scope is not None:
                from app.services.document_dual_layer_rag_service import run_dual_layer_rag
                from app.services.document_source_retrieval_service import ensure_document_source_indexes

                ensure_document_source_indexes(
                    list(dual_layer_scope.get("document_source_run_ids") or [])
                )

                outcome = run_dual_layer_rag(
                    conn,
                    question=str(answer_question or query),
                    retrieval_query=query,
                    scope=dual_layer_scope,
                    top_k=max(8, top_k * 2),
                )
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
                    for candidate in (outcome.get("selected_candidates") or [])[:top_k]
                ]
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
            s = _gs()
            general_mode = get_linearrag_general_mode([skill_id], "selected_skills")
            lr_meta = None
            if s.feature_linearrag and general_mode in ("live", "shadow"):
                hits, lr_meta = search_kb_linearrag_with_meta(
                    query=query,
                    doc_ids=bound_doc_ids,
                    top_k=top_k,
                    domain="general",
                    mode=general_mode,
                    conn=conn,
                )
            else:
                hits = search_kb_hybrid(
                    query=query,
                    doc_ids=bound_doc_ids,
                    top_k=top_k,
                    conn=conn,
                )
            table_inventory_hits = _table_inventory_rescue(
                conn,
                query=query,
                bound_doc_ids=bound_doc_ids,
                top_k=top_k,
            )
            rescue_hits = _grounded_lexical_rescue(
                conn,
                query=query,
                bound_doc_ids=bound_doc_ids,
                top_k=top_k,
            )
            prioritized_hits = [*table_inventory_hits, *rescue_hits]
            if prioritized_hits:
                seen: set[str] = set()
                deduped_prioritized_hits: list[dict[str, Any]] = []
                for hit in prioritized_hits:
                    chunk_id = str(hit.get("chunk_id") or "")
                    if not chunk_id or chunk_id in seen:
                        continue
                    seen.add(chunk_id)
                    deduped_prioritized_hits.append(hit)
                hits = [
                    *deduped_prioritized_hits,
                    *[
                        hit
                        for hit in hits
                        if str(hit.get("chunk_id") or "") not in seen
                    ],
                ][:top_k]
            if lr_meta and lr_meta.get("linearrag_general_shadow"):
                linearrag_trace.append({
                    "query": query[:200],
                    **lr_meta["linearrag_general_shadow"],
                })

            results = [
                {
                    "doc_title": hit.get("doc_title", ""),
                    "page_no": hit.get("page_no"),
                    "content": (hit.get("text") or hit.get("chunk_text") or "")[:500],
                    "score": round(float(hit.get("retrieval_score", 0.0)), 4),
                    "retrieval_mode": hit.get("_retrieval_mode"),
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
            modes = {str(item.get("retrieval_mode") or "") for item in results}
            retrieval_mode = "hybrid" if modes == {"hybrid"} else "lexical_only"
            return {"results": results, "total": len(results), "retrieval_mode": retrieval_mode}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"检索失败: {exc}"}

    return _execute
