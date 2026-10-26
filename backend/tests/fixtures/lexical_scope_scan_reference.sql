-- Test-only frozen reference: the original full-scope lexical reader
-- (HEAD fbbc6a09c SQL) under the round-2 admission policy. Every scope
-- row is normalized and matched; no index prefilter. Placeholders are
-- the table name, the original scope predicate and the facet order term.
            scope_titles AS MATERIALIZED (
              SELECT DISTINCT doc_id, lower(COALESCE(doc_title, '')) AS title_lower
              FROM {table_name} WHERE {where_sql}
            ), frequencies AS MATERIALIZED (
              SELECT priority::int AS term, pattern,
                     COUNT(DISTINCT doc_id)::float AS document_frequency
              FROM unnest(%s::text[]) WITH ORDINALITY AS patterns(pattern, priority)
              LEFT JOIN scope_titles ON title_lower LIKE pattern
              GROUP BY priority, pattern
            ), admission_input AS MATERIALIZED (
              SELECT ARRAY(SELECT pattern FROM frequencies
                           WHERE document_frequency < GREATEST(4,
                             (SELECT COUNT(*) FROM scope_titles) * 0.25)) AS title_patterns,
                     COALESCE((SELECT string_agg(term_query::text, ' | ')::tsquery
                        FROM admission_terms
                       WHERE (SELECT COUNT(DISTINCT doc_id) FROM scope_titles
                              WHERE title_lower LIKE '%%' ||
                                replace(replace(term_query::text, chr(39), ''), ':*', '') || '%%')
                             < GREATEST(4, (SELECT COUNT(*) FROM scope_titles) * 0.25)),
                               query_input.admission_tsquery) AS admission_query
              FROM query_input
            ),
            -- Normalize each source string once. Re-lowercasing concatenated
            -- long IR text dominates the coarse scan on smaller CI CPUs.
            scoped AS NOT MATERIALIZED (
              SELECT chunk_id, doc_id, updated_at,
                     chunk_tsv @@ admission_input.admission_query AS fts_match,
                     normalized_scope.match_text, normalized_scope.facet_text,
                     normalized_scope.content_text,
                     lower(COALESCE(doc_title, '')) LIKE ANY(admission_input.title_patterns) AS selective_title_match
              FROM {table_name}
              CROSS JOIN admission_input
              CROSS JOIN LATERAL (
                SELECT lower(COALESCE(search_text, '')) AS search_lower
                OFFSET 0
              ) AS search_scope
              CROSS JOIN LATERAL (
                SELECT CASE WHEN search_text IS NOT DISTINCT FROM chunk_text
                            THEN search_lower ELSE lower(COALESCE(chunk_text, '')) END AS chunk_lower,
                       lower(COALESCE(doc_title, '')) AS title_lower,
                       CASE WHEN search_text IS NULL AND evidence_text IS NOT NULL
                            THEN lower(evidence_text) END AS evidence_lower
                OFFSET 0
              ) AS lower_scope
              CROSS JOIN LATERAL (
                SELECT search_lower || ' ' ||
                       CASE WHEN search_text IS DISTINCT FROM chunk_text
                            THEN chunk_lower ELSE '' END || ' ' || title_lower AS match_text,
                       CASE WHEN search_text IS NOT NULL THEN search_lower
                            ELSE COALESCE(evidence_lower, chunk_lower) END AS facet_text,
                       search_lower || ' ' || chunk_lower AS content_text
                OFFSET 0
              ) AS normalized_scope
              WHERE {where_sql}
            ), matched AS MATERIALIZED (
              SELECT scoped.chunk_id, scoped.doc_id, scoped.updated_at, scoped.fts_match,
                     ARRAY(SELECT priority::int
                           FROM unnest(%s::text[]) WITH ORDINALITY AS terms(pattern, priority)
                           WHERE scoped.match_text LIKE pattern) AS matches,
                     scoped.facet_text LIKE ANY(%s) AS entity_match,
                     scoped.facet_text LIKE ANY(%s) AS anchor_match,
                     (SELECT COUNT(*) FROM unnest(%s::text[]) AS dimension(pattern)
                      WHERE scoped.facet_text LIKE pattern) AS dimensions,
                     (SELECT COALESCE(SUM(char_length(trim(both '%%' FROM pattern))
                                          * GREATEST(17 - priority, 1)), 0)
                      FROM unnest(%s::text[]) WITH ORDINALITY AS facets(pattern, priority)
                      WHERE scoped.facet_text LIKE pattern) AS facet_weight,
                     scoped.content_text LIKE ANY(%s) AS content_match
              FROM scoped
              WHERE scoped.fts_match OR scoped.content_text LIKE ANY(%s) OR selective_title_match
            ), coarse AS MATERIALIZED (
              SELECT chunk_id FROM matched
              WHERE cardinality(matches) > 0 OR fts_match OR entity_match OR anchor_match
              ORDER BY (CASE WHEN content_match THEN 0.08 ELSE 0 END)
                {facet_order} DESC,
                (SELECT COALESCE(SUM(1.0 / CASE WHEN document_frequency > 0 THEN document_frequency
                                   ELSE GREATEST((SELECT COUNT(*) FROM scope_titles), 1) END), 0)
                 FROM frequencies WHERE term = ANY(matches)) DESC,
                updated_at DESC, chunk_id ASC
              LIMIT %s
            ),
             