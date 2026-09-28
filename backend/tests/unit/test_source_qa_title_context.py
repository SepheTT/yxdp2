"""Title context affects ranking, never evidence or the authorized SQL scope."""
import re
import unittest
from unittest.mock import MagicMock, patch
from app.retrieval import pg_fts
from app.services import source_qa_retrieval_policy as policy
from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
from backend.tests.unit.test_document_grounded_dual_layer_rag import _bundle, AUTH


class TitleContextTests(unittest.TestCase):
    def test_title_subject_recovers_abbreviated_body_without_medical_aliases(self):
        patterns = pg_fts._title_context_patterns('成人社区获得性肺炎的抗感染治疗疗程如何确定？')
        coverage = lambda title: sum(bool(re.search(p, title, re.I)) for p in patterns) / len(patterns)
        # Captured lexical scores: the answer was below the provider cutoff.
        answer = 1.387419364452362 + coverage('中国成人社区获得性肺炎诊断和治疗指南')
        noise = 1.723417735 + coverage('质子泵抑制剂临床应用指导原则')
        self.assertGreater(answer, noise)
        generic = pg_fts._title_context_patterns('仓储设备的维护周期如何确定？')
        self.assertTrue(any(re.search(p, '仓储设备管理规范') for p in generic))
        self.assertNotIn('治疗', patterns)
        self.assertNotIn('疗程', patterns)

    def test_ascii_tokens_do_not_match_longer_words_and_literals_are_safe(self):
        patterns = pg_fts._title_context_patterns('CAP 疗程')
        self.assertTrue(any(re.search(p, '成人CAP指南', re.I) for p in patterns))
        self.assertFalse(any(re.search(p, 'Captopril guide', re.I) for p in patterns))
        with patch.object(pg_fts, 'select_lexical_query_terms', return_value=['a.b', '100%', 'a_b']):
            escaped = pg_fts._title_context_patterns('x')
        self.assertTrue(re.search(escaped[0], 'a.b'))
        self.assertFalse(re.search(escaped[0], 'axb'))
        self.assertFalse(re.search(escaped[1], '100xyz'))
        self.assertFalse(re.search(escaped[2], 'axb'))

    def test_sql_is_opt_in_parameterized_and_keeps_exact_scope(self):
        for enabled in [False, True]:
            conn = MagicMock()
            cursor = conn.cursor.return_value.__enter__.return_value
            cursor.fetchall.return_value = []
            with patch.object(pg_fts, 'pg_available', return_value=True):
                pg_fts.search_retrieval_chunks_fts('仓储设备维护周期', source_scope='kb',
                    doc_projection_triples=[('d', 'r', 'p')], require_searchable=True,
                    conn=conn, limit=180, query_facet_ranking=True, query_title_context=enabled)
            sql, params = cursor.execute.call_args.args
            self.assertEqual(sql.count('%s'), len(params))
            self.assertEqual('AS title_topic(pattern)' in sql, enabled)
            self.assertIn('projection_id', sql)
            self.assertIn("is_searchable = TRUE", sql)
            self.assertEqual(params[-1], 180)
            if enabled:
                self.assertEqual(params[-2], params[-3])
                self.assertNotIn('仓储', sql)

    def test_only_current_source_qa_enables_title_context(self):
        for version in [None, policy.LEGACY_VERSION, policy.PREVIOUS_VERSION, policy.VERSION]:
            with patch('app.services.document_dual_layer_rag_service.search_documents', return_value=_bundle([])) as search:
                retrieve_dual_layer_candidates(None, query='仓储维护周期',
                    scope={'ordinary_kb_doc_ids': ['d']}, authorization_context=AUTH,
                    rerank_fn=lambda q, docs, **kw: docs, ranking_policy=version)
            self.assertEqual(search.call_args.kwargs.get('query_title_context', False), version == policy.VERSION)


if __name__ == '__main__':
    unittest.main()
