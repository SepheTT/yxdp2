"""Candidate-driven reader contracts; real SQL equivalence lives in the PG suite."""
import unittest

from tests.unit.test_lexical_index_admission import capture_search


def cte(sql, name, following):
    return sql.split(f"{name} AS ", 1)[1].split(f"{following} AS ", 1)[0]


class CandidateDrivenTests(unittest.TestCase):
    def test_text_is_matched_only_for_candidates_and_scored_by_primary_key(self):
        for query in ("中文条目", "中文 abc"):
            c = capture_search(query, source_scope="kb", doc_projection_triples=[("d", "r", "p")])
            sql = c.sql
            # Every text function runs over candidate_rows, never the scope.
            scoped = cte(sql, "scoped", "matched")
            self.assertIn("FROM candidate_rows", scoped)
            self.assertNotIn("public.retrieval_chunks", scoped)
            scored = cte(sql, "scored", "bounds")
            self.assertIn("FROM coarse AS ids", scored)
            self.assertIn("WHERE chunk_id = ids.chunk_id", scored)
            self.assertIn("WHERE (TRUE)", scored)
            self.assertEqual(sql.count("%s"), len(c.params))

    def test_candidate_readers_are_index_driven_and_disjoint(self):
        sql = capture_search("中文条目", source_scope="kb", doc_ids=["d"]).sql
        rows = cte(sql, "candidate_rows", "scoped")
        gin, titles, admitted_titles, scan = rows.split("UNION ALL")
        self.assertIn("FROM gin_ids AS ids", gin)
        self.assertIn("WHERE chunk_id = ids.chunk_id", gin)
        self.assertIn("WHERE doc_id = titles.doc_id", titles)
        self.assertIn("c.chunk_id NOT IN (SELECT chunk_id FROM gin_ids)", titles)
        self.assertIn("FROM admission_title_ids AS a", admitted_titles)
        self.assertIn("a.chunk_id NOT IN (SELECT chunk_id FROM gin_ids)", admitted_titles)
        self.assertIn("c.chunk_id NOT IN (SELECT chunk_id FROM gin_ids)", scan)
        self.assertIn("NOT IN (SELECT chunk_id FROM admission_title_ids)", scan)
        self.assertIn("NOT EXISTS", scan)
        # Han terms only check bodies absent from their indexed search text;
        # the stored flag gates the scan (a partial index) and skips position().
        self.assertIn("c.lexical_body_in_search IS NOT TRUE OR c.lexical_analyzer_version IS DISTINCT FROM", scan)
        self.assertIn("NOT COALESCE(c.lexical_body_in_search, COALESCE(position(c.chunk_text IN c.search_text), 0) > 0)", scan)
        self.assertNotIn("lower(c.chunk_text", scan)
        # Without facets the GIN reader holds only the Han substring superset.
        self.assertIn("SELECT to_tsquery('simple', %s) AS candidate_query", cte(sql, "index_input", "gin_ids"))
        # Membership is an uncorrelated equality subquery eligible for hashing.
        member = rows.rsplit(") AS candidate", 1)[1]
        self.assertTrue("IN (SELECT member_key FROM scope_keys)" in member)
        self.assertTrue("EXISTS (SELECT 1 FROM scope_keys" not in member)

    def test_non_han_scan_keeps_every_row_eligible(self):
        sql = capture_search("中文 abc", source_scope="kb", doc_ids=["d"]).sql
        scan = cte(sql, "candidate_rows", "scoped").split("UNION ALL")[-1]
        self.assertNotIn("lexical_body_in_search IS NOT TRUE", scan)
        self.assertIn("~ %s", scan)

    def test_tsquery_admission_is_answered_by_id(self):
        sql = capture_search("中文条目", source_scope="kb", doc_ids=["d"]).sql
        self.assertNotIn("chunk_tsv @@ admission_input.admission_query AS fts_match", sql)
        coarse = cte(sql, "coarse", "scored")
        self.assertIn("chunk_id IN (SELECT chunk_id FROM admission_title_ids)", coarse)
        # The fallback tail reads admission ids by primary key, never their text.
        self.assertIn("FROM admission_ids AS a", coarse)
        self.assertIn("WHERE chunk_id = a.chunk_id", coarse)
        self.assertIn("a.chunk_id NOT IN (SELECT chunk_id FROM matched WHERE cardinality(matches) > 0)", coarse)
        facets = capture_search("中文条目", source_scope="kb", doc_ids=["d"], query_facet_ranking=True).sql
        self.assertIn("IN (SELECT chunk_id FROM admission_ids) AS fts_match", cte(facets, "matched", "coarse"))
        self.assertNotIn("admission_title_ids", facets)
        self.assertIn("SELECT admission_query || to_tsquery", cte(facets, "index_input", "gin_ids"))

    def test_scope_titles_read_the_covering_title_index(self):
        sql = capture_search("中文条目", source_scope="kb", doc_ids=["d"]).sql
        titles = cte(sql, "scope_titles", "frequencies")
        self.assertIn("SELECT DISTINCT title_row.doc_title", titles)
        # Rows whose cover-index entry could near the btree limit are read
        # through the overflow branch; together the two branches are all rows.
        self.assertIn("COALESCE(octet_length(title_row.lifecycle_identity), 0)", titles)
        self.assertIn(") <= 2000)", titles)
        self.assertIn("(NOT ((COALESCE(octet_length(title_row.doc_id), 0)", titles)
        self.assertIn("title_row.source_scope || '' = %s", titles)
        for column in ["chunk_text", "search_text", "evidence_text", "chunk_tsv"]:
            self.assertNotIn(column, titles)
