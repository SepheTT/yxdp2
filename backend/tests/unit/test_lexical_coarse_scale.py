"""Real PostgreSQL: common-term fanout cannot expand the text-scoring pool."""
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.retrieval import pg_fts
from app.services.document_ingest_contract import analyze_search_text, LEXICAL_ANALYZER_VERSION
from tests.unit.test_lexical_generic_term_scoring import Capture
from tests.unit.test_lexical_index_admission import capture_search


class CoarseScaleSQLTests(unittest.TestCase):
    def test_only_wide_keyed_scopes_preselect_and_parameters_align(self):
        for facets in (False, True):
            for size in (32, 33, 917):
                c = capture_search("药物 罕见禁忌", source_scope="kb",
                                   doc_ids=[f"d{i}" for i in range(size)],
                                   query_facet_ranking=facets, limit=180)
                self.assertEqual("preselected AS MATERIALIZED" in c.sql, size > 32)
                self.assertEqual(c.sql.count("%s"), len(c.params))
                if size > 32:
                    self.assertIn("FROM preselected", c.sql)
                    self.assertIn("AND COALESCE((", c.sql)
                    self.assertNotIn("frequency_preselection", c.sql)
                    self.assertNotIn("eligible_rows", c.sql)
                    self.assertIn("AS sampled CROSS JOIN query_input", c.sql)


class CoarseScalePGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        try:
            cls.conn.execute("CREATE TEMP TABLE coarse_scale (LIKE retrieval_chunks INCLUDING ALL)")
            cls.conn.execute("""INSERT INTO coarse_scale
                (chunk_id, doc_id, source_scope, chunk_text, search_text, doc_title,
                 chunk_tsv, lifecycle_status, is_searchable, lexical_analyzer_version,
                 lexical_body_in_search, updated_at)
                SELECT 'common-' || i, 'd' || (i %% 40), 'kb', %s, %s, '通用资料',
                       setweight(to_tsvector('simple', %s), 'A'), 'active', true, %s,
                       true, '2026-10-27' FROM generate_series(1,40000) AS i""",
                             ("药物 " * 30, "药物 " * 30,
                              analyze_search_text("药物 " * 30), LEXICAL_ANALYZER_VERSION))
            # The title deliberately contains no query term: title rescue must
            # not mask a failure of rare-keyword admission.
            body, title = "罕见禁忌需要核对。", "专项资料"
            cls.conn.execute("""INSERT INTO coarse_scale
                (chunk_id,doc_id,source_scope,chunk_text,search_text,doc_title,chunk_tsv,
                 lifecycle_status,is_searchable,lexical_analyzer_version,lexical_body_in_search,updated_at)
                VALUES ('rare','d40','kb',%s,%s,%s,to_tsvector('simple',%s),
                        'active',true,%s,true,'2020-01-01')""",
                             (body, body, title, analyze_search_text(body + ' ' + title),
                              LEXICAL_ANALYZER_VERSION))
            cls.conn.execute("ANALYZE coarse_scale")
        except BaseException:
            cls.conn.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()  # TEMP fixture is never committed to the application DB.

    def test_common_fanout_is_bounded_and_rare_hit_survives(self):
        for limit in (12, 48):
            with self.subTest(limit=limit), patch.object(pg_fts, "_table_name", return_value="coarse_scale"):
                capture = Capture(self.conn)
                hits = pg_fts.search_retrieval_chunks_fts(
                    "药物 罕见禁忌", source_scope="kb", doc_ids=[f"d{i}" for i in range(41)],
                    limit=limit, require_searchable=True, conn=capture)
                end = capture.sql.index("scored AS MATERIALIZED")
                prefix = capture.sql[:end]
                params = capture.params[:prefix.count("%s")]
                stats = self.conn.execute(prefix + """counts AS (
                    SELECT (SELECT count(*) FROM matched) AS matched,
                           (SELECT count(*) FROM coarse) AS coarse,
                           EXISTS(SELECT 1 FROM preselected WHERE chunk_id='rare') AS reserved_rare,
                           EXISTS(SELECT 1 FROM selected_terms WHERE raw_count > %s) AS reserved_common
                    ) SELECT * FROM counts""", [*params, limit * 96]).fetchone()
                # Forty thousand common hits must never reach text matching.
                # This fixture contains one complete rare term and no matching
                # common title; only its rare hit may enter the scoring pool.
                self.assertLessEqual(stats["matched"], limit)
                self.assertLessEqual(stats["coarse"], limit)
                self.assertTrue(stats["reserved_rare"])
                self.assertFalse(stats["reserved_common"], "clipped common terms displaced a complete rare term")
                self.assertIn("rare", [h["chunk_id"] for h in hits])

    def test_actual_plan_uses_bounded_gin_queries_without_global_or_reader(self):
        with patch.object(pg_fts, "_table_name", return_value="coarse_scale"):
            capture = Capture(self.conn)
            pg_fts.search_retrieval_chunks_fts(
                "药物 罕见禁忌", source_scope="kb", doc_ids=[f"d{i}" for i in range(41)],
                limit=48, require_searchable=True, conn=capture)
        plan = self.conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + capture.sql,
                                 capture.params).fetchone()["QUERY PLAN"][0]["Plan"]
        def nodes(node):
            yield node
            for child in node.get("Plans", []):
                yield from nodes(child)
        all_nodes = list(nodes(plan))
        root = next(n for n in all_nodes if n.get('Subplan Name') == 'CTE term_probes')
        probes = list(nodes(root))
        self.assertTrue(any(n.get('Node Type') == 'Bitmap Index Scan'
                            and n.get('Actual Loops', 0) > 0
                            and 'chunk_tsv' in n.get('Index Cond', '') for n in probes))
        limits = [n for n in probes if n.get('Node Type') == 'Limit']
        self.assertTrue(limits)
        self.assertTrue(all(n['Actual Rows'] <= 96 * 48 + 1 for n in limits))
        # PG may use a sequential scan for a term present in every row. It
        # must stop after the bounded prefix, rather than scanning the corpus.
        for n in probes:
            if n.get('Relation Name') == 'coarse_scale':
                self.assertLessEqual(n['Actual Rows'] + n.get('Rows Removed by Filter', 0),
                                     96 * 48 + 2)
        for stage in ('matched', 'coarse', 'scored'):
            stage_node = next(n for n in all_nodes if n.get('Subplan Name') == 'CTE ' + stage)
            self.assertLessEqual(stage_node['Actual Rows'], 48)

    def test_native_title_reads_keep_distinct_titles_across_version_keys(self):
        with self.conn.transaction(force_rollback=True):
            self.conn.execute("UPDATE coarse_scale SET run_id='r'")
            self.conn.execute("""INSERT INTO coarse_scale
                (chunk_id,doc_id,run_id,source_scope,chunk_text,search_text,doc_title,chunk_tsv,
                 lifecycle_status,is_searchable,lexical_analyzer_version,lexical_body_in_search,updated_at)
                SELECT 'rare-version',doc_id,'other',source_scope,chunk_text,search_text,doc_title,chunk_tsv,
                       lifecycle_status,is_searchable,lexical_analyzer_version,lexical_body_in_search,updated_at
                FROM coarse_scale WHERE chunk_id='rare'""")
            pairs = [(f'd{i}', 'r') for i in range(41)] + [('d40', 'other')]
            title_sets = []
            for covered in (False, True):
                with patch.object(pg_fts, '_table_name', return_value='coarse_scale'), \
                     patch.object(pg_fts, '_body_flag_schema', return_value=(True, covered)):
                    capture = Capture(self.conn)
                    pg_fts.search_retrieval_chunks_fts('药物 罕见禁忌', source_scope='kb',
                        doc_run_pairs=pairs, limit=12, require_searchable=True, conn=capture)
                end = capture.sql.index('), frequencies AS MATERIALIZED')
                prefix = capture.sql[:end] + ') '
                titles = self.conn.execute(prefix + 'SELECT * FROM scope_titles ORDER BY doc_id, title_lower',
                                           capture.params[:prefix.count('%s')]).fetchall()
                title_sets.append(titles)
            self.assertEqual(title_sets[0], title_sets[1])
            self.assertEqual(len(title_sets[1]), 41)

    def test_reserve_cannot_admit_wrong_scope_inactive_hidden_or_helper(self):
        with patch.object(pg_fts, "_table_name", return_value="coarse_scale"):
            for assignment in ("doc_id='outside'", "source_scope='document_source'",
                               "lifecycle_status='inactive'", "is_searchable=false",
                               "retrieval_tier='semantic_search_unit'"):
                with self.subTest(assignment=assignment), self.conn.transaction(force_rollback=True):
                    self.conn.execute("UPDATE coarse_scale SET " + assignment + " WHERE chunk_id='rare'")
                    hits = pg_fts.search_retrieval_chunks_fts(
                        "药物 罕见禁忌", source_scope="kb", doc_ids=[f"d{i}" for i in range(41)],
                        limit=12, require_searchable=True, conn=self.conn)
                    self.assertNotIn("rare", [h["chunk_id"] for h in hits])

    def test_wide_reserves_keep_exact_version_and_lifecycle_keys(self):
        docs = [f"d{i}" for i in range(41)]
        cases = [
            (dict(doc_projection_triples=[(d, 'r', 'p') for d in docs]),
             "run_id='r',projection_id='p'", ["run_id='wrong'", "projection_id='wrong'"]),
            (dict(doc_run_pairs=[(d, 'r') for d in docs]), "run_id='r'", ["run_id='wrong'"]),
            (dict(legacy_doc_ids=docs), "run_id=NULL", ["run_id='staged'"]),
            (dict(lifecycle_scopes=[(d, 'seed', 'identity', 'hash') for d in docs]),
             "retrieval_tier='seed',lifecycle_identity='identity',lifecycle_hash='hash'",
             ["lifecycle_identity='wrong'", "lifecycle_hash='wrong'", "run_id='staged'",
              "projection_id='staged'", "retrieval_tier='approved_derived'"]),
        ]
        with patch.object(pg_fts, "_table_name", return_value="coarse_scale"):
            for scope, allowed, denied in cases:
                with self.subTest(scope=next(iter(scope))), self.conn.transaction(force_rollback=True):
                    self.conn.execute("UPDATE coarse_scale SET " + allowed + " WHERE chunk_id='rare'")
                    def search():
                        return pg_fts.search_retrieval_chunks_fts(
                            "药物 罕见禁忌", source_scope="kb", limit=12,
                            require_searchable=True, conn=self.conn, **scope)
                    self.assertIn('rare', [h['chunk_id'] for h in search()])
                    for assignment in denied:
                        with self.subTest(assignment=assignment), self.conn.transaction(force_rollback=True):
                            self.conn.execute("UPDATE coarse_scale SET " + assignment + " WHERE chunk_id='rare'")
                            self.assertNotIn('rare', [h['chunk_id'] for h in search()])
