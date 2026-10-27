"""Index prefilter equals scope scanning under the same admission policy."""
import re
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from app.retrieval import pg_fts
from app.services.document_ingest_contract import LEXICAL_ANALYZER_VERSION, analyze_search_text


class Capture:
    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params):
        self.sql, self.params = sql, params

    def fetchall(self):
        return []


def capture_search(query, **kwargs):
    capture = Capture()
    with patch.object(pg_fts, "pg_available", return_value=True):
        pg_fts.search_retrieval_chunks_fts(query, conn=capture, **kwargs)
    return capture


def replace_fragment(sql, params, start, end, replacement, values):
    """Splice parameters with their SQL fragment instead of magic offsets."""
    first = sql[:start].count('%s')
    last = first + sql[start:end].count('%s')
    return sql[:start] + replacement + sql[end:], [*params[:first], *values, *params[last:]]


REFERENCE_SQL = (Path(__file__).parents[1] / 'fixtures/lexical_scope_scan_reference.sql').read_text()
FACET_ORDER = "+ entity_match::int + anchor_match::int + LEAST(dimensions,8)*0.2 + LEAST(facet_weight,96)*0.005"


def scope_scan_reference(sql, params, scope_kwargs):
    """Rewrite a candidate-driven statement into the frozen full-scope reader.

    Everything up to the coarse pool (titles, admission, normalization,
    matching, coarse order) is replaced by the original SQL, which reads and
    normalizes every scope row; scoring reads the scope again by predicate.
    Non-coarse readers are returned unchanged. No database access.
    """
    if 'gin_ids AS MATERIALIZED' not in sql:
        return sql, params
    # The one-character reader still renders the original scope predicate.
    reference = capture_search('甲', **scope_kwargs)
    where = re.search(r'WHERE \((.*?)\) AND chunk_tsv @@', reference.sql, re.S).group(1)
    scope = reference.params[1:-2]
    table = re.search(r'FROM selected JOIN (\S+) AS result', sql).group(1)
    if 'scope_keys AS MATERIALIZED' in sql:
        start = sql.index('scope_keys AS MATERIALIZED')
        sql, params = replace_fragment(sql, params, start, sql.index('rank_terms AS MATERIALIZED', start), '', [])
    patterns = params[sql[:sql.index('frequencies AS MATERIALIZED')].count('%s')]
    start, end = sql.index('scope_titles AS MATERIALIZED'), sql.index('scored AS MATERIALIZED')
    coarse_limit = params[sql[:end].count('%s') - 1]
    # scored: content floor (2), title match, strong title, then facet arrays.
    facets = params[sql[:end].count('%s') + 4:][:6] if scope_kwargs.get('query_facet_ranking') else [[]] * 6
    facet_patterns, _, entities, anchors, dimensions, _ = facets
    frozen = REFERENCE_SQL.format(table_name=table, where_sql=where,
                                  facet_order=FACET_ORDER if scope_kwargs.get('query_facet_ranking') else '')
    values = [*scope, patterns, *scope, patterns, entities, anchors, dimensions, facet_patterns,
              patterns, patterns, coarse_limit]
    sql, params = replace_fragment(sql, params, start, end, frozen + ' ', values)
    scored = sql.index('scored AS MATERIALIZED')
    before, rest = sql[:scored], sql[scored:]
    rest = re.sub(r'FROM \(\s*SELECT score_row\.\* FROM coarse AS ids.*?\) AS score_rows',
                  f'FROM {table}', rest, count=1, flags=re.S)
    sql = before + rest
    start = sql.index('WHERE (TRUE)', scored)
    return replace_fragment(sql, params, start, start + len('WHERE (TRUE)'),
                            f'WHERE ({where}) AND chunk_id IN (SELECT chunk_id FROM coarse)', scope)


class ScopeScanConnection(Capture):
    """Execute the frozen full-scope reference reader for the same request."""

    def __init__(self, conn, scope_kwargs):
        self.conn = conn
        self.scope_kwargs = scope_kwargs

    def execute(self, sql, params):
        self.cur = self.conn.execute(*scope_scan_reference(sql, params, self.scope_kwargs))

    def fetchall(self):
        return self.cur.fetchall()


class IndexAdmissionOfflineTests(unittest.TestCase):
    def test_provable_patterns_use_all_adjacent_bigrams(self):
        self.assertEqual(pg_fts._substring_superset_query(["%甲乙丙%", "%丁戊%"]),
                         "(甲乙 & 乙丙) | (丁戊)")

    def test_unprovable_patterns_keep_full_scope(self):
        for pattern in ["%甲%", "%abc%", "%甲a%", "%甲-乙%", "%ＡＢ%", "%甲_乙%",
                        "%甲%乙%", "%甲\\乙%", "%甲 乙%", "甲乙", "%㐀乙%"]:
            with self.subTest(pattern=pattern):
                self.assertIsNone(pg_fts._substring_superset_query(["%甲乙%", pattern]))

    def test_safe_substrings_are_present_in_shared_analyzer(self):
        for parts in product(["甲乙", "丙丁", "中文"], ["", "A", "！", " ", "Ａ"]):
            text = "".join(parts)
            lexemes = set(analyze_search_text(text).split())
            for i in range(len(text) - 1):
                pattern = text[i:i + 2]
                if pg_fts._substring_superset_query([f"%{pattern}%"]):
                    self.assertIn(pattern, lexemes)

    def test_entire_admitted_han_range_preserves_adjacent_bigrams(self):
        for codepoint in range(0x4E00, 0xA000):
            text = "甲" + chr(codepoint) + "乙"
            lexemes = set(analyze_search_text(text).split())
            self.assertTrue(text[:2] in lexemes and text[1:] in lexemes,
                            "Han bigram analyzer contract changed")

    def test_scope_shapes_and_parameter_order_are_preserved(self):
        for source, scope in [
            ("kb", {"doc_run_pairs": [("d", "r")]}),
            ("kb", {"doc_projection_triples": [("d", "r", "p")]}),
            ("kb", {"legacy_doc_ids": ["d"]}),
            ("kb", {"lifecycle_scopes": [("d", "seed", "i", "h")]}),
            ("document_source", {"run_ids": ["r"]}),
        ]:
            for facets in [False, True]:
                for query in ["中文条目", "中文 abc", "甲%乙 中文"]:
                    with self.subTest(source=source, scope=next(iter(scope)), facets=facets, query=query):
                        kwargs = dict(source_scope=source, require_searchable=True,
                                      query_facet_ranking=facets, **scope)
                        c = capture_search(query, **kwargs)
                        self.assertEqual(c.sql.count("%s"), len(c.params))
                        index = c.sql.split("gin_ids AS MATERIALIZED", 1)[1].split("admission_ids", 1)[0]
                        self.assertIn("WHERE chunk_tsv @@ index_input.candidate_query", index)
                        self.assertNotIn("unnest", index)
                        self.assertNotIn("lower(", index)
                        old_sql, old_params = scope_scan_reference(c.sql, c.params, kwargs)
                        self.assertEqual(old_sql.count("%s"), len(old_params))
                        self.assertNotIn("candidate_rows", old_sql)
                        self.assertNotIn("scope_keys", old_sql)
                        self.assertIn("FROM scoped", old_sql)

    def test_non_han_terms_use_the_narrow_scan_not_the_full_scope_reader(self):
        # Latin infixes cannot be proven by the index; one narrow pass finds
        # them with a raw case superset and lower() verifies candidates only.
        c = capture_search("phab", source_scope="kb", doc_ids=["d"])
        self.assertIn("gin_ids AS MATERIALIZED", c.sql)
        self.assertIn("COALESCE(c.search_text, '') ~ %s", c.sql)
        self.assertIn("[pP][hH][aA][bB]", c.params)
        self.assertEqual(c.sql.count("%s"), len(c.params))

    def test_case_superset_regex_covers_every_lower_source(self):
        self.assertEqual(pg_fts._case_superset_regex("%mg%"), "[mM][gG]")
        self.assertEqual(pg_fts._case_superset_regex("%20%"), "20")
        self.assertEqual(pg_fts._case_superset_regex("%a.b%"), "[aA]\\.[bB]")
        self.assertEqual(pg_fts._case_superset_regex("%ik%"), "[iI\u0130\u00cc\u00cd\u0128]\u0307?[kK\u212a]")
        for pattern in ["%x_y%", "%x%y%", "%a b%", "%é%", "%x\\y%", "ab"]:
            with self.subTest(pattern=pattern):
                self.assertIsNone(pg_fts._case_superset_regex(pattern))
        # Every code point whose (full) lowercase yields an ASCII letter is in
        # that letter's class (Python's casing tables, locale independent).
        for codepoint in range(0x110000):
            ch = chr(codepoint)
            for low in set(ch.lower()) & set("abcdefghijklmnopqrstuvwxyz"):
                with self.subTest(codepoint=f"U+{codepoint:04X}"):
                    self.assertTrue(re.match(pg_fts._case_superset_regex(f"%{low}%"), ch))

    def test_single_character_and_patient_reader_unchanged(self):
        for query, kwargs in [("甲", {"source_scope": "kb", "doc_ids": ["d"]}),
                              ("中文", {"source_scope": "patient_record",
                                        "doc_projection_triples": [("d", "r", "p")]})]:
            c = capture_search(query, **kwargs)
            self.assertNotIn("gin_ids", c.sql)
            self.assertEqual(c.sql.count("%s"), len(c.params))


class LexicalIndexEquivalencePGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.core.database import get_conn
        cls.manager = get_conn()
        try:
            cls.conn = cls.manager.__enter__()
        except Exception as exc:
            raise unittest.SkipTest(f"local PostgreSQL unavailable ({type(exc).__name__})") from None
        # All mutations are TEMP and rolled back. No schema initialization.
        try:
            cls.conn.execute("CREATE TEMP TABLE lexical_equivalence (LIKE retrieval_chunks INCLUDING ALL)")
            rows = [
                ("body", "普通标题", "甲乙丙 中文条目", "甲乙丙 中文条目", "甲乙丙 中文条目", LEXICAL_ANALYZER_VERSION),
                ("title", "甲乙丙", "完全无关", "完全无关", "完全无关", LEXICAL_ANALYZER_VERSION),
                ("body_only", "普通标题", "甲乙丙", "异文", "甲乙丙", LEXICAL_ANALYZER_VERSION),
                ("enriched", "普通标题", "甲乙丙", "章节：第一章\n甲乙丙", "甲乙丙", LEXICAL_ANALYZER_VERSION),
                ("truncated", "普通标题", "甲乙丙", "章节" * 6000, "甲乙丙", LEXICAL_ANALYZER_VERSION),
                ("evidence_only", "普通标题", "异文", "异文", "甲乙丙", LEXICAL_ANALYZER_VERSION),
                ("english", "Case Title", "AlphaBeta FULL", "AlphaBeta FULL", "AlphaBeta FULL", LEXICAL_ANALYZER_VERSION),
                ("fullwidth", "普通标题", "ＡＢＣ 甲，乙", "ＡＢＣ 甲，乙", "ＡＢＣ 甲，乙", LEXICAL_ANALYZER_VERSION),
                ("null_search", "普通标题", "甲乙丙", None, "甲乙丙", None),
                ("legacy", "普通标题", "甲乙丙", "甲乙丙", "甲乙丙", None),
                ("punctuation", "普通标题", "甲-乙 甲_乙 甲%乙", "甲-乙 甲_乙 甲%乙", "甲-乙 甲_乙 甲%乙", LEXICAL_ANALYZER_VERSION),
                ("late_evidence", "普通标题", "异文", "异文", "异文" * 3100 + "甲乙丙", LEXICAL_ANALYZER_VERSION),
                # Case folding sources: ASCII upper case, KELVIN SIGN, dotted I,
                # digits next to letters, a Latin body absent from search_text.
                ("upper_latin", "Dose Table", "PPI 20MG 甲乙", "PPI 20MG 甲乙", "PPI 20MG", LEXICAL_ANALYZER_VERSION),
                ("kelvin", "普通标题", "\u212aelvin 20mg", "\u212aelvin 20mg", "\u212aelvin", LEXICAL_ANALYZER_VERSION),
                ("dotted_i", "普通标题", "\u0130NDEX ppi", "\u0130NDEX ppi", "\u0130NDEX", LEXICAL_ANALYZER_VERSION),
                ("latin_body_only", "普通标题", "PPI dosing", "异文", "PPI dosing", LEXICAL_ANALYZER_VERSION),
                ("latin_title", "PPI 说明书", "完全无关", "完全无关", "完全无关", LEXICAL_ANALYZER_VERSION),
            ]
            # Round 2: single-character-only loss plus literal recall controls.
            for key, text in [("redundant", "的"), ("prefix_only", "明亮"),
                              ("isolated_iron", "铁"), ("isolated_calcium", "钙"),
                              ("mixed", "维生素C"), ("latin_single", "C"),
                              ("numeric", "20mg"), ("retained_bigram", "甲乙")]:
                rows.append((key, "普通标题", text, text, text, LEXICAL_ANALYZER_VERSION))
            for i, (key, title, body, search, evidence, version) in enumerate(rows):
                cls.conn.execute(
                    "INSERT INTO lexical_equivalence "
                    "(chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,"
                    "search_text,evidence_text,chunk_tsv,lexical_analyzer_version,"
                    "is_searchable,lifecycle_status,updated_at) "
                    "VALUES (%s,'kb',%s,'r','p',%s,%s,%s,%s,to_tsvector('simple',%s),%s,true,'active','2026-10-19')",
                    (key, f"d{i}", title, body, search, evidence,
                     analyze_search_text(search or "") if version else "", version),
                )
            cls.doc_ids = [f"d{i}" for i in range(len(rows))]
            # More than two same-document/title ties exercises the title
            # window, deduplication and final chunk-id tiebreaker.
            cls.conn.execute(
                "INSERT INTO lexical_equivalence "
                "(chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,"
                "search_text,evidence_text,chunk_tsv,lexical_analyzer_version,"
                "is_searchable,lifecycle_status,updated_at) "
                "SELECT 'title-tie-' || n, source_scope,doc_id,run_id,projection_id,"
                "doc_title,chunk_text,search_text,evidence_text,chunk_tsv,"
                "lexical_analyzer_version,is_searchable,lifecycle_status,updated_at "
                "FROM lexical_equivalence CROSS JOIN generate_series(1,3) AS rows(n) "
                "WHERE chunk_id='title'"
            )
            # Same doc with different titles must keep distinct title-frequency
            # entries. Stale projections/runs and hidden rows must not leak.
            for key, doc, run, projection, source, title, version, searchable, status in [
                ("other-title", "d1", "r", "p", "kb", "中文条目", LEXICAL_ANALYZER_VERSION, True, "active"),
                ("nonmatching-title", "d1", "r", "p", "kb", "其他标题", LEXICAL_ANALYZER_VERSION, True, "active"),
                ("stale-run", "d1", "old-r", "p", "kb", "甲乙丙", None, True, "active"),
                ("stale-projection", "d1", "r", "old-p", "kb", "甲乙丙", "", True, "active"),
                ("hidden", "d1", "r", "p", "kb", "甲乙丙", None, False, "active"),
                ("inactive", "d1", "r", "p", "kb", "甲乙丙", None, True, "retired"),
                ("legacy-doc", "legacy-doc", None, None, "kb", "甲乙丙", "old", True, "active"),
                ("lifecycle-doc", "lifecycle-doc", None, None, "kb", "甲乙丙", "", True, "active"),
                ("source-null", None, "r", "p", "document_source", "甲乙丙", None, True, "active"),
                ("source-other-title", None, "r", "p", "document_source", "其他标题", LEXICAL_ANALYZER_VERSION, True, "active"),
            ]:
                cls.conn.execute(
                    "INSERT INTO lexical_equivalence "
                    "(chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,"
                    "search_text,evidence_text,chunk_tsv,lexical_analyzer_version,is_searchable,"
                    "lifecycle_status,retrieval_tier,lifecycle_identity,lifecycle_hash,updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,'无关正文','无关正文','无关正文',"
                    "to_tsvector('simple',%s),%s,%s,%s,'seed','identity','hash','2026-10-19')",
                    (key, source, doc, run, projection, title, analyze_search_text("无关正文"),
                     version, searchable, status),
                )
            cls.conn.execute("ANALYZE lexical_equivalence")
        except BaseException:
            cls.conn.rollback()
            cls.manager.__exit__(None, None, None)
            raise

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.manager.__exit__(None, None, None)

    def test_candidates_order_and_scores_equal_original_sql(self):
        queries = ["甲乙丙", "中文条目", "ALPHABETA", "phab", "ＡＢＣ", "甲，乙", "甲-乙", "甲_乙", "甲%乙", "甲", "甲乙 ABC",
                   "ppi", "PPI 20mg", "kelvin", "index ppi", "20mg 甲乙", "ppi 说明书", "dosing"]
        shapes = [{"doc_run_pairs": [(d, "r") for d in self.doc_ids]},
                  {"doc_projection_triples": [(d, "r", "p") for d in self.doc_ids]}]
        for shape in shapes:
            for query in queries:
                for facets in [False, True]:
                    with self.subTest(query=query, facets=facets, shape=next(iter(shape))):
                        with patch.object(pg_fts, "_table_name", return_value="lexical_equivalence"), \
                             patch.object(pg_fts, "pg_available", return_value=True):
                            kwargs = dict(source_scope="kb", limit=40, require_searchable=True,
                                          prioritize_query_terms=True, query_facet_ranking=facets,
                                          query_title_context=True, **shape)
                            before = pg_fts.search_retrieval_chunks_fts(
                                query, conn=ScopeScanConnection(self.conn, kwargs), **kwargs)
                            after = pg_fts.search_retrieval_chunks_fts(query, conn=self.conn, **kwargs)
                        self.assertTrue(before == after, "candidate payloads, order or lexical scores differ")
                        if query == "甲乙丙" and not facets:
                            ids = {row["chunk_id"] for row in after}
                            self.assertTrue({"body_only", "enriched", "truncated"} <= ids)
                            self.assertTrue("evidence_only" not in ids)

    def _index_plan(self, pairs):
        # A tiny table may rationally use a sequential scan. Verify index
        # eligibility, with planner settings restored even if EXPLAIN fails.
        with patch.object(pg_fts, "_table_name", return_value="lexical_equivalence"):
            c = capture_search("甲乙丙", source_scope="kb", doc_run_pairs=pairs)
        self.conn.execute("SAVEPOINT lexical_index_plan")
        try:
            self.conn.execute("SET LOCAL enable_seqscan = off")
            plan = self.conn.execute("EXPLAIN (FORMAT JSON) " + c.sql, c.params).fetchone()["QUERY PLAN"][0]["Plan"]
        finally:
            self.conn.execute("ROLLBACK TO SAVEPOINT lexical_index_plan")
            self.conn.execute("RELEASE SAVEPOINT lexical_index_plan")
        def walk(node):
            yield node
            for child in node.get("Plans", []):
                yield from walk(child)
        return plan, walk

    def test_gin_predicate_has_an_index_plan_before_scope_join(self):
        # Library-wide scopes (> 32 documents) keep the GIN admission path.
        plan, walk = self._index_plan([("d0", "r")] + [(f"absent-{i}", "r") for i in range(40)])
        for stage in ("term_probes",):
            gin = next(n for n in walk(plan) if n.get("Subplan Name") == "CTE " + stage)
            # On this tiny fixture PG can prefer the source-scope btree with
            # an FTS filter even with seqscan disabled. The populated scale
            # fixture separately checks actual Bitmap Index Scan execution.
            self.assertTrue(any("chunk_tsv" in n.get("Index Cond", "") + n.get("Filter", "")
                                for n in walk(gin)))
            self.assertTrue(any(n.get("Index Name") for n in walk(gin)))
        # Wide readers never enumerate the global OR hit set; matching and
        # scoring read only the bounded union by primary key.
        matched = next(n for n in walk(plan) if n.get("Subplan Name") == "CTE matched")
        self.assertTrue(any("chunk_id" in n.get("Index Cond", "") for n in walk(matched)))
        scored = next(n for n in walk(plan) if n.get("Subplan Name") == "CTE scored")
        self.assertTrue(any("chunk_id" in n.get("Index Cond", "") for n in walk(scored)))

    def test_small_scope_reads_its_documents_by_index_before_any_tsquery(self):
        plan, walk = self._index_plan([("d0", "r")])
        rows = next(n for n in walk(plan) if n.get("Subplan Name") == "CTE scope_index_rows")
        self.assertTrue(any("doc_id" in n.get("Index Cond", "") for n in walk(rows)))
        gin = next(n for n in walk(plan) if n.get("Subplan Name") == "CTE gin_ids")
        self.assertTrue(not any(n.get("Relation Name") == "lexical_equivalence" for n in walk(gin)),
                        "small scope gin_ids reads the chunk table")
        scored = next(n for n in walk(plan) if n.get("Subplan Name") == "CTE scored")
        self.assertTrue(any("chunk_id" in n.get("Index Cond", "") for n in walk(scored)))

    def test_candidate_reader_equals_scope_scan_for_all_scope_shapes(self):
        scopes = [
            ("kb", {"doc_ids": self.doc_ids}),
            ("kb", {"doc_projection_triples": [(d, "r", "p") for d in self.doc_ids]}),
            ("kb", {"doc_run_pairs": [(d, "r") for d in self.doc_ids]}),
            ("kb", {"legacy_doc_ids": ["legacy-doc"]}),
            ("kb", {"lifecycle_scopes": [("lifecycle-doc", "seed", "identity", "hash")]}),
            ("kb", {"doc_projection_triples": [(d, "r", "p") for d in self.doc_ids],
                    "legacy_doc_ids": ["legacy-doc"],
                    "lifecycle_scopes": [("lifecycle-doc", "seed", "identity", "hash")]}),
            ("kb", {"doc_projection_triples": [("d0", "r", "p"), ("d0", "r", "p")],
                    "doc_run_pairs": [("d0", "r")], "doc_ids": ["d0", "legacy-doc"],
                    "legacy_doc_ids": ["legacy-doc", "lifecycle-doc"],
                    "lifecycle_scopes": [("lifecycle-doc", "seed", "identity", "hash")]}),
            ("document_source", {"run_ids": ["r"]}),
        ]
        with patch.object(pg_fts, "_table_name", return_value="lexical_equivalence"), \
             patch.object(pg_fts, "pg_available", return_value=True):
            for source, shape in scopes:
                for query in ["甲乙丙", "中文条目", "无关正文", "ppi 20mg", "甲%乙 中文"]:
                    for facets in [False, True]:
                        for limit in [2, 40]:
                            with self.subTest(source=source, shape=tuple(shape), query=query,
                                              facets=facets, limit=limit):
                                kwargs = dict(source_scope=source, require_searchable=True,
                                              query_facet_ranking=facets, query_title_context=True,
                                              prioritize_query_terms=True, limit=limit, **shape)
                                actual = pg_fts.search_retrieval_chunks_fts(query, conn=self.conn, **kwargs)
                                previous = pg_fts.search_retrieval_chunks_fts(
                                    query, conn=ScopeScanConnection(self.conn, kwargs), **kwargs)
                                self.assertTrue(actual == previous,
                                                "candidate payloads, order or scores differ")

    def test_round2_removes_single_only_matches_and_keeps_literal_recall(self):
        # Exact-version triples: the all-versions doc_ids shape also admits
        # stale-run/stale-projection rows of d1, which sort before "title" in
        # the original two-row title window, so "title" was never returned
        # there (HEAD included). That is the fixture, not a lost title entry.
        kwargs = dict(source_scope="kb", doc_projection_triples=[(d, "r", "p") for d in self.doc_ids],
                      limit=100, require_searchable=True, prioritize_query_terms=True)
        with patch.object(pg_fts, "_table_name", return_value="lexical_equivalence"), \
             patch.object(pg_fts, "pg_available", return_value=True):
            with patch.object(pg_fts, "_build_admission_tsquery", side_effect=lambda query, full: full):
                before = pg_fts.search_retrieval_chunks_fts(
                    '甲乙丙的说明', conn=ScopeScanConnection(self.conn, kwargs), **kwargs)
            after = pg_fts.search_retrieval_chunks_fts('甲乙丙的说明', conn=self.conn, **kwargs)
            reference = pg_fts.search_retrieval_chunks_fts(
                '甲乙丙的说明', conn=ScopeScanConnection(self.conn, kwargs), **kwargs)
            self.assertTrue(after == reference, 'scope-scan literal-recall reference differs')
            old = {row['chunk_id']: row for row in before}
            new = {row['chunk_id']: row for row in after}
            self.assertTrue({'redundant', 'prefix_only'} <= old.keys(), 'full-admission control missing')
            self.assertTrue({'redundant', 'prefix_only'}.isdisjoint(new), 'redundant unigram admitted')
            # LIKE-only body hits, title-only hits and bigram matches survive.
            for key in ['body_only', 'truncated', 'title', 'retained_bigram']:
                with self.subTest(recall=key):
                    self.assertTrue(key in new, 'literal-recall control missing')
            self.assertEqual(new['retained_bigram']['_lexical_score'],
                             old['retained_bigram']['_lexical_score'])
            for query, expected in [('铁 与 钙', {'isolated_iron', 'isolated_calcium'}),
                                    ('铁', {'isolated_iron'}),
                                    ('维生素C、铁', {'isolated_iron', 'mixed', 'latin_single'}),
                                    ('维生素C', {'mixed', 'latin_single'}),
                                    ('甲乙 20mg', {'numeric'}), ('20mg', {'numeric'}),
                                    ('ppi', {'upper_latin', 'dotted_i', 'latin_body_only', 'latin_title'})]:
                with self.subTest(query=query):
                    hits = pg_fts.search_retrieval_chunks_fts(query, conn=self.conn, **kwargs)
                    reference = pg_fts.search_retrieval_chunks_fts(
                        query, conn=ScopeScanConnection(self.conn, kwargs), **kwargs)
                    self.assertTrue(hits == reference, 'scope-scan literal-recall reference differs')
                    self.assertTrue(expected <= {row['chunk_id'] for row in hits}, 'literal recall missing')
