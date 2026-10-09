def _named_document_fragments(query: str, titles: dict[str, str]) -> dict[str, str]:
    """Literal title fragments only; no drug aliases or inferred document IDs.

    Keep the longest checkable title subject, bounded to two matching documents.
    Generic fragments shared by more documents cannot authorize a reserve.
    """
    normalized = _normalize_source_title(query)
    matches = {}
    for doc_id, title in titles.items():
        title = _normalize_source_title(title)
        match = SequenceMatcher(None, normalized, title, autojunk=False).find_longest_match()
        fragment = normalized[match.a:match.a + match.size]
        if len(fragment) < 4:
            continue
        if fragment.isascii():
            # Title normalization removes separators. Check identifier bounds
            # on the original question, so "Crestor indications" remains a
            # literal match while "Captopril" cannot name a CAP document.
            literal_pattern = r"[\s_\-‐‑‒–—―]*".join(re.escape(c) for c in fragment)
            literal_query = unicodedata.normalize("NFKC", query).casefold()
            if not re.search(r"(?<![a-z0-9])" + literal_pattern + r"(?![a-z0-9])", literal_query):
                continue
        matches[doc_id] = fragment
    longest = max(map(len, matches.values()), default=0)
    matches = {d: f for d, f in matches.items() if len(f) == longest}
    return matches if len(matches) <= 2 else {}

def _named_document_topic_hits(conn: Any, *, query: str, scope: ResolvedRetrievalScope) -> list[dict[str, Any]]:
    """Locate named-document chapters inside exact authorized projection triples."""
    named = _named_document_fragments(query, {d: scope.authoritative_doc_title(d) for d in scope.doc_ids})
    exact = [s for s in scope.canonical_scopes if s.doc_id in named]
    if not exact:
        return []
    triples = ([s.doc_id for s in exact], [s.active_parse_run_id for s in exact], [s.active_projection_id for s in exact])
    paths = fetch_all(conn, """SELECT DISTINCT doc_id,section_path_json FROM kb_chunks
        WHERE (doc_id,parse_run_id,projection_id) IN
              (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))""", triples)
    normalized = _normalize_source_title(query)
    matched = []
    for row in paths:
        residual = normalized.replace(named[row['doc_id']], '', 1)
        path = _normalized_section_path(row.get('section_path_json'))
        labels = [_normalize_source_title(s).strip('【】') for s in path]
        if any(len(label) >= 2 and label in residual for label in labels):
            matched.append((row['doc_id'], json.dumps(path, ensure_ascii=False)))
    if not matched:
        return []
    rows = fetch_all(conn, f"""SELECT * FROM (
        SELECT kb_chunk_id AS chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
               semantic_parent_id,child_order_in_parent,source_unit_id,page_no,paragraph_id,
               evidence_text_hash,section_path_json,source_ref_json AS source_ref,chunk_order,
               COALESCE(evidence_text,chunk_text) AS evidence_text,
               ROW_NUMBER() OVER(PARTITION BY doc_id ORDER BY chunk_order,kb_chunk_id) AS topic_order
        FROM kb_chunks WHERE (doc_id,parse_run_id,projection_id) IN
               (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))
          AND (doc_id,section_path_json::jsonb) IN
               (SELECT doc_id,path::jsonb FROM unnest(%s::text[],%s::text[]) AS wanted(doc_id,path))
          AND {exclude_figure_text_sql('source_ref_json')}
        ) AS located WHERE topic_order <= 2 ORDER BY topic_order,doc_id LIMIT 4""",
        (*triples, [m[0] for m in matched], [m[1] for m in matched]))
    return [{**row, 'retrieval_score': 0.0, 'named_document_topic_anchor': True,
             'matched_document_fragment': named[row['doc_id']]} for row in rows]