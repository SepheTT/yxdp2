"""Scope-first narrow scan: frozen previous reader, exact PG results and plans."""
from itertools import product
import unittest
from unittest.mock import patch

from app.retrieval import pg_fts
from tests.unit.test_lexical_index_admission import capture_search
from tests.unit import test_lexical_scope_hash_membership as hash_fixture
from tests.unit.test_lexical_scope_hash_membership import (
    SCOPE_SHAPES, mixed_scope,
)


PREFILTER = " AND c.doc_id IN (SELECT doc_id FROM scope_keys)"


def previous_reader(sql):
    # Only the replaced narrow-scan predicate; no scoring/admission rewrites.
    return sql.replace(PREFILTER, "")


def plan_nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from plan_nodes(child)


def narrow_scan_query(capture):
    sql = capture.sql
    cte_end = sql.index(", candidate_rows AS NOT MATERIALIZED")
    start = sql.index("SELECT c.*, FALSE FROM scope_hash_equivalence AS c")
    end = sql.index("\n              ) AS candidate", start)
    first = sql[:start].count("%s")
    count = sql[start:end].count("%s")
    return (sql[:cte_end] + " SELECT * FROM (" + sql[start:end] + ") AS narrow_scan",
            [*capture.params[:sql[:cte_end].count("%s")], *capture.params[first:first + count]])


class ScanScopeOfflineTests(unittest.TestCase):
    def test_all_five_kinds_prefilter_scan_with_plain_indexable_membership(self):
        for _, argument, _, _ in SCOPE_SHAPES:
            for query in ("中文条目", "phab", "20", "20mg", "部门规章-处方管理办法.pdf", "甲%乙 中文"):
                with self.subTest(kind=argument, query=query):
                    c = capture_search(query, source_scope="kb", **{argument: mixed_scope()[argument]})
                    self.assertTrue(c.sql.count(PREFILTER) == 1, "narrow scan scope prefilter missing")
                    self.assertTrue(c.sql.count("%s") == len(c.params), "SQL parameter mismatch")
                    old = previous_reader(c.sql)
                    self.assertTrue(PREFILTER not in old, "reference still has prefilter")
                    self.assertTrue("IN (SELECT member_key FROM scope_keys)" in old,
                                    "exact membership removed from reference")

    def test_wide_scope_keeps_original_scan_without_extra_semijoin(self):
        c = capture_search("中文 20mg", source_scope="kb", doc_ids=[f"doc-{i}" for i in range(1000)])
        scan = c.sql[c.sql.rindex("SELECT c.*, FALSE FROM "):
                     c.sql.index("\n              ) AS candidate")]
        self.assertTrue(PREFILTER not in scan, "wide scope pays extra semijoin cost")
        self.assertTrue("LATERAL" not in scan and "OFFSET" not in scan,
                        "scan join method forced for wide scopes")

    def test_cutoff_counts_distinct_documents_not_version_keys(self):
        for size in (1, 32, 33):
            c = capture_search("20mg", source_scope="kb", doc_ids=[f"doc-{i}" for i in range(size)])
            self.assertTrue((PREFILTER in c.sql) == (size <= 32), "scope cutoff changed")
        c = capture_search("20mg", source_scope="kb",
                           doc_run_pairs=[("same-doc", f"run-{i}") for i in range(1000)])
        self.assertTrue(PREFILTER in c.sql, "versions incorrectly counted as documents")

    def test_non_keyed_document_reader_unchanged(self):
        c = capture_search("中文 20mg", source_scope="document_source", run_ids=["run"])
        self.assertTrue(PREFILTER not in c.sql, "non-keyed reader changed")


class ScanScopePGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hash_fixture.ScopeHashMembershipPGTests.setUpClass.__func__(cls)
        try:
            # Unrelated documents make a single-document scope selective without
            # relying on session planner switches or changing production indexes.
            cls.conn.execute("""INSERT INTO scope_hash_equivalence
                (chunk_id,doc_id,source_scope,chunk_text,search_text,doc_title,chunk_tsv,
                 lifecycle_status,is_searchable,lexical_analyzer_version,updated_at)
                SELECT 'background-' || i, 'background-' || i, 'kb',
                       'AlphaBeta 20mg 中文条目', 'AlphaBeta 20mg 中文条目', '无关标题',
                       to_tsvector('simple', 'AlphaBeta 20mg 中文条目'),
                       'active',true,'old-analyzer','2026-10-20'
                FROM generate_series(1,8000) AS i""")
            cls.conn.execute("ANALYZE scope_hash_equivalence")
        except BaseException:
            hash_fixture.ScopeHashMembershipPGTests.tearDownClass.__func__(cls)
            raise

    tearDownClass = classmethod(hash_fixture.ScopeHashMembershipPGTests.tearDownClass.__func__)

    def capture(self, query, scope, **kwargs):
        with patch.object(pg_fts, "_table_name", return_value="scope_hash_equivalence"):
            return capture_search(query, source_scope="kb", require_searchable=True,
                                  query_title_context=True, **scope, **kwargs)

    def test_exact_payload_scores_and_order_for_every_kind_nulls_and_queries(self):
        scopes = [{arg: mixed_scope()[arg]} for _, arg, _, _ in SCOPE_SHAPES] + [mixed_scope()]
        for scope, query, facets, limit in product(
                scopes, ["中文条目", "phab", "20", "20mg", "中文 20mg", "甲%乙 中文"], [False, True], [2, 40]):
            with self.subTest(kinds=tuple(scope), query=query, facets=facets, limit=limit):
                c = self.capture(query, scope, query_facet_ranking=facets, limit=limit)
                after = self.conn.execute(c.sql, c.params).fetchall()
                before = self.conn.execute(previous_reader(c.sql), c.params).fetchall()
                self.assertTrue(after == before, "payload, score or order differs")
                if query in ("phab", "20", "20mg") or (query == "中文条目" and tuple(scope) != ("lifecycle_scopes",)):
                    self.assertTrue(bool(before), "equivalence control unexpectedly empty")

    def test_null_scope_keys_preserve_strict_sql_membership(self):
        # Inject actual SQL NULLs after the public API's string normalization,
        # so NULL keys (including a NULL doc_id) are exercised, not the text None.
        for _, argument, columns, _ in SCOPE_SHAPES:
            for null_column in range(len(columns)):
                with self.subTest(kind=argument, null_column=null_column):
                    c = self.capture("phab 中文", {argument: mixed_scope()[argument]})
                    first = c.sql[:c.sql.index("scope_keys AS MATERIALIZED")].count("%s")
                    params = list(c.params)
                    params[first + null_column] = [None] * len(params[first + null_column])
                    after = self.conn.execute(c.sql, params).fetchall()
                    before = self.conn.execute(previous_reader(c.sql), params).fetchall()
                    self.assertTrue(after == before and not before, "NULL key membership changed")

    def test_small_scope_narrow_scan_uses_no_chunk_sequential_scan(self):
        for query, facets in product(["phab", "20", "20mg", "中文条目", "部门规章-处方管理办法.pdf"], [False, True]):
            with self.subTest(query=query, facets=facets):
                c = self.capture(query, dict(doc_run_pairs=[("run-doc", "r")]), query_facet_ranking=facets)
                sql, params = narrow_scan_query(c)
                plan = self.conn.execute("EXPLAIN (FORMAT JSON) " + sql, params).fetchone()["QUERY PLAN"][0]["Plan"]
                scans = [n for n in plan_nodes(plan) if n.get("Relation Name") == "scope_hash_equivalence"
                         and n.get("Alias") == "c"]
                self.assertTrue(bool(scans), "narrow scan missing from plan")
                self.assertTrue(not any(n.get("Node Type") == "Seq Scan" for n in scans),
                                "small scope narrow scan sequentially scans chunks")


if __name__ == "__main__":
    unittest.main()
