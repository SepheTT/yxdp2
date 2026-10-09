def discover_canonical_documents_literal(
    conn: Any,
    *,
    resolved_scope: ResolvedRetrievalScope,
    exact_scopes: tuple[CanonicalDocumentScope, ...],
    literal_keyword: str,
    limit: int,
    exclude_chunk_ids: list[str] | None = None,
    ranking_query: str = "",
    preferred_doc_ids: list[str] | None = None,
    scanned_doc_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Find document identities in an authorized frozen scope; return no evidence."""

    if resolved_scope._seal is not _RESOLVED_SCOPE_SEAL or any(
        item not in resolved_scope.canonical_scopes for item in exact_scopes
    ):
        raise DocumentRetrievalGatewayError("untrusted_resolved_scope")
    keyword = str(literal_keyword or "")
    key = layout_find_key(keyword)
    if not key or "\x00" in keyword or len(keyword.encode("utf-8")) > 256:
        raise DocumentRetrievalGatewayError("literal_keyword_invalid")
    if not exact_scopes:
        return []
    # Keep the whole authorized frozen scope in the same bounded SQL pass.
    # Least-visited documents advance continuation before relevance: a large
    # early document cannot monopolize every batch, and its remaining units
    # stay reachable after the other documents have had a turn.
    relevance_sql, relevance_params = _literal_relevance_rank(ranking_query)
    return fetch_all(
        conn,
        f"""SELECT c.doc_id,
                  BOOL_OR(POSITION(%s IN COALESCE(c.evidence_text,c.chunk_text)) > 0) AS exact_match,
                  MAX({relevance_sql}) AS relevance,
                  COUNT(*) OVER() AS total_document_matches
             FROM kb_chunks c
            WHERE (c.doc_id,c.parse_run_id,c.projection_id) IN
                  (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
              AND (POSITION(%s IN COALESCE(c.evidence_text,c.chunk_text)) > 0
                   OR POSITION(%s IN TRANSLATE(COALESCE(c.evidence_text,c.chunk_text),%s,'')) > 0)
              AND NOT (c.kb_chunk_id = ANY(%s::text[]))
            GROUP BY c.doc_id
            ORDER BY (SELECT COUNT(*) FROM unnest(%s::text[]) visited(doc_id)
                       WHERE visited.doc_id=c.doc_id),
                     (c.doc_id=ANY(%s::text[])) DESC,relevance DESC,exact_match DESC,c.doc_id
            LIMIT %s""",
        (
            keyword, *relevance_params,
            [item.doc_id for item in exact_scopes],
            [item.active_parse_run_id for item in exact_scopes],
            [item.active_projection_id for item in exact_scopes],
            keyword, key, LAYOUT_WHITESPACE, exclude_chunk_ids or [],
            scanned_doc_ids or [], preferred_doc_ids or [], max(1, min(int(limit), 64)),
        ),
    )
