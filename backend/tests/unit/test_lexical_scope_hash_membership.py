"""Hashable scope membership vs the pre-change EXISTS/OR reader on real PG."""
import unittest
from itertools import product
from unittest.mock import patch

from app.retrieval import pg_fts
from app.services.document_ingest_contract import LEXICAL_ANALYZER_VERSION, analyze_search_text
from tests.unit.test_lexical_index_admission import Capture, capture_search


SCOPE_SHAPES = (
    ("projection", "doc_projection_triples", ("doc_id", "run_id", "projection_id"),
     "run_id = scope.run_id AND projection_id = scope.projection_id"),
    ("run", "doc_run_pairs", ("doc_id", "run_id"), "run_id = scope.run_id"),
    ("lifecycle", "lifecycle_scopes",
     ("doc_id", "retrieval_tier", "lifecycle_identity", "lifecycle_hash"),
     "run_id IS NULL AND projection_id IS NULL AND retrieval_tier = scope.retrieval_tier "
     "AND lifecycle_identity = scope.lifecycle_identity AND lifecycle_hash = scope.lifecycle_hash"),
    ("legacy", "legacy_doc_ids", ("doc_id",), "run_id IS NULL"),
    ("all", "doc_ids", ("doc_id",), "TRUE"),
)
ALL_COLUMNS = ("doc_id", "run_id", "projection_id", "retrieval_tier",
               "lifecycle_identity", "lifecycle_hash")


def mixed_scope():
    return dict(doc_projection_triples=[("projection-doc", "r", "p"),
                                       ("projection-doc", "other", "other")],
                doc_run_pairs=[("run-doc", "r")],
                lifecycle_scopes=[("lifecycle-doc", "seed", "identity", "hash")],
                legacy_doc_ids=["legacy-doc"], doc_ids=["all-doc"])


def candidate_predicate(sql):
    start = sql.index(") AS candidate\n") + len(") AS candidate")
    start = sql.index("WHERE ", start) + len("WHERE ")
    return sql[start:sql.index("OFFSET 0", start)].strip()


def old_scope_reader(sql, kwargs):
    """Freeze only the replaced SQL; admission, scoring and parameters stay put.

    These are the original five typed columns, EXISTS/OR predicate and per-key
    title reader from 35d8dff52, independent of the new key encoder.
    """
    if "scope_keys AS MATERIALIZED" not in sql:
        return sql  # Schema probes and non-keyed readers are unchanged.
    definitions, conditions = [], []
    for kind, argument, columns, condition in SCOPE_SHAPES:
        if not kwargs.get(argument):
            continue
        selected = ", ".join(c if c in columns else f"NULL::text AS {c}" for c in ALL_COLUMNS)
        arrays = ", ".join("%s::text[]" for _ in columns)
        definitions.append(f"SELECT '{kind}'::text AS kind, {selected} "
                           f"FROM unnest({arrays}) AS keys({', '.join(columns)})")
        conditions.append(f"(scope.kind = '{kind}' AND {condition})")

    def old_condition(alias):
        import re
        return re.sub(r"(?<![.\w])(run_id|projection_id|retrieval_tier|lifecycle_identity|lifecycle_hash)\b",
                      rf"{alias}.\1", " OR ".join(conditions))

    # Split off the unchanged source/tier/searchability predicate.
    predicate = candidate_predicate(sql)
    new_member = predicate[predicate.index(" AND ((") + len(" AND "):]
    for alias in ("candidate", "tail", "title_row"):
        old_member = f"({old_condition(alias)})"
        if alias != "title_row":
            old_member = ("EXISTS (SELECT 1 FROM scope_keys AS scope "
                          f"WHERE scope.doc_id = {alias}.doc_id AND {old_member})")
        sql = sql.replace(new_member.replace("candidate.", f"{alias}."), old_member)
    sql = sql.replace("FROM (SELECT DISTINCT doc_id FROM scope_keys) AS scope",
                      "FROM scope_keys AS scope")
    start = sql.index("scope_keys AS MATERIALIZED")
    end = sql.index("rank_terms AS MATERIALIZED", start)
    return sql[:start] + "scope_keys AS MATERIALIZED (" + " UNION ".join(definitions) + "), " + sql[end:]


class OldScopeConnection(Capture):
    def __init__(self, conn, kwargs):
        self.conn, self.kwargs = conn, kwargs

    def execute(self, sql, params):
        self.cur = self.conn.execute(old_scope_reader(sql, self.kwargs), params)

    def fetchall(self):
        return self.cur.fetchall()


def membership_query(capture, old=False, kwargs=None):
    sql = old_scope_reader(capture.sql, kwargs) if old else capture.sql
    start = sql.index("scope_keys AS MATERIALIZED")
    end = sql.index("rank_terms AS MATERIALIZED", start)
    first = sql[:start].count("%s")
    count = sql[start:end].count("%s")
    cte = sql[start:end].rstrip().rstrip(",")
    return (f"WITH {cte} SELECT candidate.chunk_id FROM scope_hash_equivalence AS candidate "
            f"WHERE {candidate_predicate(sql)}", [*capture.params[first:first + count], "kb"])


def relational_nodes(node):
    yield node
    for child in node.get("Plans", []):
        if child.get("Parent Relationship") not in {"InitPlan", "SubPlan"}:
            yield from relational_nodes(child)


def scope_scan_inner_loops(node):
    """Find the bad join, including a scope scan wrapped in Materialize/Agg."""
    found = []
    if node.get("Node Type") == "Nested Loop":
        for child in node.get("Plans", []):
            if child.get("Parent Relationship") == "Inner" and any(
                n.get("Node Type") == "CTE Scan" and n.get("CTE Name") == "scope_keys"
                for n in relational_nodes(child)
            ):
                found.append(node)
    for child in node.get("Plans", []):
        found.extend(scope_scan_inner_loops(child))
    return found


class ScopeHashOfflineTests(unittest.TestCase):
    def test_only_present_kinds_generate_keys_for_candidates_titles_and_tail(self):
        for _, argument, _, _ in SCOPE_SHAPES:
            scope = {argument: mixed_scope()[argument]}
            c = capture_search("中文条目", source_scope="kb", **scope)
            members = candidate_predicate(c.sql)
            self.assertTrue(members.count("IN (SELECT member_key FROM scope_keys)") == 1,
                            "unexpected membership subqueries")
            self.assertTrue("EXISTS (SELECT 1 FROM scope_keys" not in c.sql,
                            "old correlated membership remains")
            self.assertTrue("scope.kind" not in c.sql, "old kind OR remains")
            self.assertTrue(c.sql.count("%s") == len(c.params), "parameter count differs")
            if argument != "lifecycle_scopes":
                self.assertTrue("length(candidate.lifecycle_identity)" not in c.sql,
                                "unused lifecycle key generated")

    def test_old_reader_restores_all_three_membership_sites_and_title_driver(self):
        probe = "SELECT has_column, has_title_index FROM schema_probe"
        self.assertTrue(old_scope_reader(probe, {}) == probe, "schema probe rewritten")
        kwargs = dict(source_scope="kb", require_searchable=True, **mixed_scope())
        for facets in (False, True):
            c = capture_search("中文条目", query_facet_ranking=facets, **kwargs)
            old = old_scope_reader(c.sql, kwargs)
            self.assertTrue("member_key" not in old, "reference still uses new keys")
            self.assertTrue("FROM scope_keys AS scope" in old, "old title driver missing")
            self.assertTrue("scope.doc_id = candidate.doc_id" in old, "old membership missing")
            self.assertTrue(old.count("%s") == len(c.params), "reference parameters differ")

    def test_plan_detector_allows_outer_scope_driver_and_hashed_subplans(self):
        scan = {"Node Type": "CTE Scan", "CTE Name": "scope_keys"}
        bad = {"Node Type": "Nested Loop", "Plans": [
            {"Node Type": "Materialize", "Parent Relationship": "Inner", "Plans": [scan]}]}
        self.assertTrue(len(scope_scan_inner_loops(bad)) == 1, "inner scan not detected")
        good = {"Node Type": "Nested Loop", "Plans": [dict(scan, **{"Parent Relationship": "Outer"}),
            {"Node Type": "Index Scan", "Parent Relationship": "Inner", "Plans": [
                dict(scan, **{"Parent Relationship": "SubPlan"})]}]}
        self.assertTrue(not scope_scan_inner_loops(good), "hash subplan confused with inner relation")


class ScopeHashMembershipPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.core.database import get_conn
        cls.manager = get_conn()
        try:
            cls.conn = cls.manager.__enter__()
        except Exception as exc:
            raise unittest.SkipTest(f"local PostgreSQL unavailable ({type(exc).__name__})") from None
        try:
            cls.conn.execute("CREATE TEMP TABLE scope_hash_equivalence (LIKE retrieval_chunks INCLUDING ALL)")
            rows = []
            # Every NULL and partial lifecycle mismatch, across all five kinds;
            # the same doc has multiple runs, projections and distinct titles.
            combinations = product(
                ["projection-doc", "run-doc", "lifecycle-doc", "legacy-doc", "all-doc", None],
                [None, "r", "other"], [None, "p", "other"],
                [None, "seed", "other"], [None, "identity", "other"], [None, "hash", "other"])
            for i, fields in enumerate(combinations):
                body = ["中文条目", "AlphaBeta 20mg", "无关正文"][i % 3]
                title = "中文条目" if i % 4 == 0 else f"标题 {fields[1]} {fields[2]}"
                rows.append((f"matrix-{i}", *fields, title, body, body, body,
                             analyze_search_text(body), LEXICAL_ANALYZER_VERSION))
            # These collide under plain delimiter concatenation, but not under
            # length-prefix encoding; include delimiters and multi-byte text.
            cls.collision_pair = [("分隔\x1fr", "尾:1"), ("分隔", "r\x1f尾:1")]
            for i, (doc, run) in enumerate(cls.collision_pair):
                rows.append((f"delimiter-{i}", doc, run, "p", None, None, None,
                             "中文条目", "中文条目", "中文条目", "中文条目",
                             analyze_search_text("中文条目"), LEXICAL_ANALYZER_VERSION))
            with cls.conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO scope_hash_equivalence "
                    "(chunk_id,doc_id,run_id,projection_id,retrieval_tier,lifecycle_identity,lifecycle_hash,"
                    "doc_title,chunk_text,search_text,evidence_text,chunk_tsv,lexical_analyzer_version,"
                    "source_scope,is_searchable,lifecycle_status,updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s,"
                    "'kb',true,'active','2026-10-20')", rows)
            cls.conn.execute("ANALYZE scope_hash_equivalence")
        except BaseException:
            cls.conn.rollback()
            cls.manager.__exit__(None, None, None)
            raise

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.manager.__exit__(None, None, None)

    def capture(self, scope, **kwargs):
        with patch.object(pg_fts, "_table_name", return_value="scope_hash_equivalence"):
            return capture_search("中文条目", source_scope="kb", require_searchable=True, **scope, **kwargs)

    def test_chunk_sets_equal_exists_or_for_every_scope_and_overlap(self):
        scopes = [{arg: mixed_scope()[arg]} for _, arg, _, _ in SCOPE_SHAPES]
        scopes += [mixed_scope(), dict(mixed_scope(), doc_run_pairs=[("projection-doc", "r"), ("run-doc", "r")]),
                   {"doc_run_pairs": [self.collision_pair[0]]}]
        for scope in scopes:
            with self.subTest(kinds=tuple(scope)):
                c = self.capture(scope)
                after = {r["chunk_id"] for r in self.conn.execute(*membership_query(c))}
                before = {r["chunk_id"] for r in self.conn.execute(*membership_query(c, True, scope))}
                self.assertTrue(after == before, "scope membership chunk sets differ")
                self.assertTrue(bool(before), "empty equivalence control")
                if scope == {"doc_run_pairs": [self.collision_pair[0]]}:
                    self.assertTrue(after == {"delimiter-0"}, "encoded field boundaries collide")

    def test_search_payload_order_and_scores_equal_pre_change_reader(self):
        scopes = [{arg: mixed_scope()[arg]} for _, arg, _, _ in SCOPE_SHAPES] + [mixed_scope()]
        with patch.object(pg_fts, "_table_name", return_value="scope_hash_equivalence"), \
             patch.object(pg_fts, "pg_available", return_value=True):
            for scope, query, facets, limit in product(scopes, ["中文条目", "phab", "中文 20mg", "甲%乙 中文"],
                                                       [False, True], [2, 40]):
                with self.subTest(kinds=tuple(scope), query=query, facets=facets, limit=limit):
                    kwargs = dict(source_scope="kb", require_searchable=True, query_facet_ranking=facets,
                                  query_title_context=True, prioritize_query_terms=True, limit=limit, **scope)
                    before = pg_fts.search_retrieval_chunks_fts(
                        query, conn=OldScopeConnection(self.conn, kwargs), **kwargs)
                    after = pg_fts.search_retrieval_chunks_fts(query, conn=self.conn, **kwargs)
                    self.assertTrue(after == before, "result payload, order or exact scores differ")

    def test_explain_has_no_scope_keys_scan_on_nested_loop_inner(self):
        # Match the observed key cardinality without requiring a large corpus.
        mixed = mixed_scope()
        mixed["doc_projection_triples"] += [(f"background-{i}", "r", "p") for i in range(736)]
        projection_only = {"doc_projection_triples": mixed_scope()["doc_projection_triples"] + [
            (f"background-{i}", "r", "p") for i in range(740)]}
        for scope, facets in product([projection_only, mixed], [False, True]):
            with self.subTest(kinds=tuple(scope), facets=facets):
                c = self.capture(scope, query_facet_ranking=facets)
                plan = self.conn.execute("EXPLAIN (FORMAT JSON) " + c.sql, c.params).fetchone()["QUERY PLAN"][0]["Plan"]
                # Assert only the measured anti-pattern; index choice and costs
                # remain free to vary on this deliberately small TEMP corpus.
                self.assertTrue(not scope_scan_inner_loops(plan), "scope_keys scanned as nested-loop inner")
