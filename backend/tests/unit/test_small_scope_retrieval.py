"""Small-scope index admission: exact old/new PG results and plan row bounds."""
import re
import unittest
from itertools import product
from unittest.mock import patch

from app.retrieval import pg_fts
from app.services.document_source_version_service import filter_default_doc_ids
from tests.unit.test_lexical_index_admission import capture_search
from tests.unit.test_lexical_scope_hash_membership import SCOPE_SHAPES, mixed_scope
from tests.unit import test_lexical_scan_scope as scan_fixture


def previous_reader(sql):
    """Restore only the three global id reads and the old GIN payload reader."""
    sql = re.sub(r"scope_index_rows AS MATERIALIZED \(.*?\),\s*index_input AS",
                 "index_input AS", sql, count=1, flags=re.S)
    sql = sql.replace("FROM scope_index_rows", "FROM scope_hash_equivalence")
    return sql.replace("""SELECT c.*, TRUE AS gin_hit FROM gin_ids AS ids
                CROSS JOIN LATERAL (
                  SELECT * FROM scope_hash_equivalence WHERE chunk_id = ids.chunk_id OFFSET 0
                ) AS c""", """SELECT c.*, TRUE AS gin_hit FROM index_input
                CROSS JOIN LATERAL (
                  SELECT * FROM scope_hash_equivalence
                  WHERE chunk_tsv @@ index_input.candidate_query
                  OFFSET 0
                ) AS c""")


class SmallScopeOfflineTests(unittest.TestCase):
    def test_all_five_keys_bound_every_index_read_without_new_parameters(self):
        for _, argument, _, _ in SCOPE_SHAPES:
            for query, facets in product(["中文条目", "phab", "20", "资料.pdf"], [False, True]):
                with self.subTest(kind=argument, query=query, facets=facets):
                    c = capture_search(query, source_scope="kb", query_facet_ranking=facets,
                                       **{argument: mixed_scope()[argument]})
                    self.assertTrue("scope_index_rows AS MATERIALIZED" in c.sql,
                                    "bounded index input missing")
                    self.assertTrue("WHERE doc_id IN (SELECT doc_id FROM scope_keys)" in c.sql,
                                    "document prefilter missing")
                    self.assertTrue("FROM scope_index_rows CROSS JOIN index_input" in c.sql,
                                    "global GIN id reader remains")
                    self.assertTrue("FROM scope_index_rows CROSS JOIN admission_input" in c.sql
                                    or "SELECT chunk_id FROM gin_ids" in c.sql,
                                    "global admission reader remains")
                    if not facets:
                        self.assertTrue("FROM scope_index_rows AS a CROSS JOIN admission_input" in c.sql,
                                        "global title admission remains")
                    self.assertTrue(c.sql.count("%s") == len(c.params), "parameter mismatch")

    def test_cutoff_uses_distinct_docs_and_wide_non_keyed_paths_stay_global(self):
        for size in (1, 7, 32, 33, 1000):
            c = capture_search("中文条目", source_scope="kb", doc_ids=[f"d{i}" for i in range(size)])
            self.assertTrue(("scope_index_rows AS" in c.sql) == (size <= 32), "cutoff changed")
            if size > 32:
                self.assertIn("term_probes AS MATERIALIZED", c.sql)
                self.assertNotIn("WHERE chunk_tsv @@ index_input.candidate_query", c.sql)
                self.assertIn("WHERE chunk_id = preselected.chunk_id", c.sql)
        c = capture_search("中文条目", source_scope="kb",
                           doc_run_pairs=[("same", f"r{i}") for i in range(1000)])
        self.assertTrue("scope_index_rows AS" in c.sql, "versions counted as documents")
        for kwargs in [dict(source_scope="document_source", run_ids=["r"]),
                       dict(source_scope="patient_record", doc_projection_triples=[("d", "r", "p")])]:
            self.assertTrue("scope_index_rows AS" not in capture_search("中文条目", **kwargs).sql,
                            "non-keyed reader changed")

    def test_reference_restores_all_replaced_reads_and_keeps_exact_membership(self):
        with patch.object(pg_fts, "_table_name", return_value="scope_hash_equivalence"):
            c = capture_search("中文条目", source_scope="kb", **mixed_scope())
        old = previous_reader(c.sql)
        self.assertTrue("scope_index_rows" not in old, "reference still bounded")
        self.assertTrue("TRUE AS gin_hit FROM index_input" in old, "old payload read missing")
        self.assertTrue("IN (SELECT member_key FROM scope_keys)" in old, "membership changed")
        self.assertTrue(old.count("%s") == len(c.params), "reference parameter mismatch")


class SmallScopePGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scan_fixture.ScanScopePGTests.setUpClass.__func__(cls)
        try:
            # Include filename hits and SQL NULL search/title text as well as
            # the reference fixture's NULL version/lifecycle fields.
            from app.services.document_ingest_contract import analyze_search_text
            rows = []
            for i, doc in enumerate(["projection-doc", "run-doc", "lifecycle-doc", "legacy-doc", "all-doc"]):
                body = "资料-20.pdf AlphaBeta 中文条目"
                rows.append((f"filename-{i}", doc, "r" if i < 2 else None,
                             "p" if i == 0 else None, "seed" if i == 2 else None,
                             "identity" if i == 2 else None, "hash" if i == 2 else None,
                             body, analyze_search_text(body)))
            with cls.conn.cursor() as cur:
                cur.executemany("""INSERT INTO scope_hash_equivalence
                    (chunk_id,doc_id,run_id,projection_id,retrieval_tier,lifecycle_identity,lifecycle_hash,
                     chunk_text,chunk_tsv,source_scope,is_searchable,lifecycle_status,updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),'kb',true,'active','2026-10-20')""", rows)
            cls.conn.execute("ANALYZE scope_hash_equivalence")
        except BaseException:
            scan_fixture.ScanScopePGTests.tearDownClass.__func__(cls)
            raise

    tearDownClass = classmethod(scan_fixture.ScanScopePGTests.tearDownClass.__func__)
    capture = scan_fixture.ScanScopePGTests.capture

    def test_exact_payload_order_and_scores_all_keys_multiple_docs_nulls_and_queries(self):
        scopes = [{arg: mixed_scope()[arg]} for _, arg, _, _ in SCOPE_SHAPES] + [mixed_scope()]
        # Same document under different runs, plus a second document per kind.
        for scope, (_, arg, _, _) in zip(scopes, SCOPE_SHAPES):
            first = scope[arg][0]
            scope[arg].append(("all-doc", *first[1:]) if isinstance(first, tuple) else "all-doc")
        queries = ["中文条目", "AlphaBeta", "phab", "20", "20mg", "中文 20mg", "资料-20.pdf", "甲%乙 中文"]
        for scope, query, facets, limit in product(scopes, queries, [False, True], [2, 40]):
            with self.subTest(kinds=tuple(scope), query=query, facets=facets, limit=limit):
                c = self.capture(query, scope, query_facet_ranking=facets, limit=limit)
                after = self.conn.execute(c.sql, list(c.params)).fetchall()
                before = self.conn.execute(previous_reader(c.sql), list(c.params)).fetchall()
                self.assertTrue(after == before, "payload, order or exact scores differ")
                if query in ("AlphaBeta", "phab", "20", "20mg", "资料-20.pdf"):
                    self.assertTrue(bool(before), "equivalence control empty")

    def test_null_scope_keys_are_not_admitted(self):
        for _, arg, columns, _ in SCOPE_SHAPES:
            for column in range(len(columns)):
                c = self.capture("phab 中文", {arg: mixed_scope()[arg]})
                first = c.sql[:c.sql.index("scope_keys AS MATERIALIZED")].count("%s")
                params = list(c.params)  # capture.params may be a tuple: never mutate it.
                params[first + column] = [None] * len(params[first + column])
                after = self.conn.execute(c.sql, params).fetchall()
                before = self.conn.execute(previous_reader(c.sql), params).fetchall()
                self.assertTrue(after == before and not before, "NULL membership changed")

    def test_explain_index_ids_are_bounded_before_tsquery_with_no_global_gin(self):
        for scope, facets in product([mixed_scope(), dict(doc_run_pairs=[("run-doc", "r")])], [False, True]):
            c = self.capture("中文条目", scope, query_facet_ranking=facets)
            end = c.sql.index(", candidate_rows AS NOT MATERIALIZED")
            for name in ["gin_ids", "admission_ids"] + ([] if facets else ["admission_title_ids"]):
                sql = c.sql[:end] + f" SELECT chunk_id FROM {name}"
                params = list(c.params[:sql[:end].count("%s")])
                plan = self.conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).fetchone()["QUERY PLAN"][0]["Plan"]
                nodes = list(scan_fixture.plan_nodes(plan))
                self.assertTrue(any(n.get("CTE Name") == "scope_index_rows" for n in nodes),
                                "index input not materialized")
                self.assertTrue(not any("chunk_tsv" in n.get("Index Cond", "") for n in nodes),
                                "global tsvector index still read")
                selected_docs = {v[0] if isinstance(v, tuple) else v for values in scope.values() for v in values}
                bound = self.conn.execute("SELECT count(*) AS n FROM scope_hash_equivalence WHERE doc_id=ANY(%s)",
                                          (list(selected_docs),)).fetchone()["n"]
                self.assertTrue(plan["Actual Rows"] <= bound, "id reader emits outside scope")
                sources = [n for n in nodes if n.get("Subplan Name") == "CTE scope_index_rows"]
                self.assertTrue(len(sources) == 1, "scoped index input missing from plan")
                self.assertTrue(sources[0]["Actual Rows"] <= bound, "materialized input exceeds document bound")
                reads = [n for n in scan_fixture.plan_nodes(sources[0])
                         if n.get("Relation Name") == "scope_hash_equivalence"]
                # Inspect only the replaced index input. Title statistics and
                # other existing CTEs retain their own cost-based read plans.
                self.assertTrue(bool(reads), "document-index base read missing")
                self.assertTrue(all(n.get("Node Type") != "Seq Scan" for n in reads),
                                "small scope scans all chunks")


class SourceEligibilityProjectionTests(unittest.TestCase):
    def test_selects_only_eligibility_fields_preserving_order_nulls_history_and_missing(self):
        rows = [dict(doc_id="current", source_version_state="current", default_retrieval_excluded=False),
                dict(doc_id="null", source_version_state=None, default_retrieval_excluded=None),
                dict(doc_id="old", source_version_state="superseded", default_retrieval_excluded=False),
                dict(doc_id="staged", source_version_state="staged", default_retrieval_excluded=False),
                dict(doc_id="excluded", source_version_state="current", default_retrieval_excluded=True)]
        with patch("app.services.document_source_version_service.fetch_all", return_value=rows) as fetch:
            result = filter_default_doc_ids(object(), ["old", "null", "current", "current", "staged", "excluded", "missing"],
                                            historical_doc_ids={"old", "staged", "excluded"})
        self.assertTrue(result == (["old", "null", "current", "excluded"], {"source_staged": 1, "source_missing": 1}),
                        "eligibility semantics changed")
        sql = fetch.call_args.args[1]
        columns = sql.split("SELECT ")[1].split(" FROM")[0].split(",")
        self.assertTrue(columns == ["doc_id", "source_version_state", "default_retrieval_excluded"],
                        "document_source_version_service.py: eligibility column projection")
        with patch("app.services.document_source_version_service.fetch_all") as fetch:
            self.assertTrue(filter_default_doc_ids(object(), []) == ([], {}), "empty input changed")
            self.assertTrue(fetch.call_count == 0, "empty input queries database")


class SourceEligibilityPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.core.database import get_conn
        cls.manager = get_conn()
        try:
            cls.conn = cls.manager.__enter__()
        except Exception as exc:
            raise unittest.SkipTest(f"local PostgreSQL unavailable ({type(exc).__name__})") from None
        try:
            cls.conn.execute("CREATE TEMP TABLE kb_documents (doc_id text, source_version_state text, default_retrieval_excluded boolean, large_body text)")
            cls.conn.execute("""INSERT INTO kb_documents
                SELECT 'd' || i || '-' || j, state, excluded, repeat('large body', 10000)
                FROM unnest(ARRAY[NULL,'current','superseded','staged','current']) WITH ORDINALITY AS s(state,i)
                CROSS JOIN unnest(ARRAY[NULL::boolean,false,true]) WITH ORDINALITY AS e(excluded,j)""")
        except BaseException:
            cls.conn.rollback()
            cls.manager.__exit__(None, None, None)
            raise

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.manager.__exit__(None, None, None)

    def test_narrow_projection_equals_old_whole_row_json_for_all_states(self):
        from app.services.document_source_version_service import eligibility_reason
        rows = self.conn.execute("SELECT to_jsonb(d) AS old, doc_id,source_version_state,default_retrieval_excluded FROM kb_documents d").fetchall()
        for row in rows:
            self.assertTrue(eligibility_reason(row) == eligibility_reason(row["old"]), "NULL/boolean semantics differ")
        ids = [r["doc_id"] for r in rows] + ["d1-1", "missing"]
        old_rows = self.conn.execute("SELECT doc_id,to_jsonb(d) AS source_state FROM kb_documents d WHERE doc_id=ANY(%s)", (ids,)).fetchall()
        for history in [set(), {"d3-1", "d4-1", "d5-3"}]:
            by_id = {r["doc_id"]: r["source_state"] for r in old_rows}
            keep, excluded = [], {}
            for doc in dict.fromkeys(ids):
                reason = eligibility_reason(by_id[doc]) if doc in by_id else "source_missing"
                if reason in {"source_superseded", "source_default_excluded"} and doc in history and doc in by_id:
                    reason = None
                if reason:
                    excluded[reason] = excluded.get(reason, 0) + 1
                else:
                    keep.append(doc)
            actual = filter_default_doc_ids(self.conn, ids, historical_doc_ids=history)
            self.assertTrue(actual == (keep, excluded), "whole-row and narrow eligibility differ")
