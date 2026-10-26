"""Round 2 deliberately drops redundant Han-only matches, never rank terms."""
import unittest

from app.retrieval import pg_fts
from app.services.document_ingest_contract import analyze_search_text
from tests.unit.test_lexical_index_admission import capture_search


class SingleCharacterAdmissionTests(unittest.TestCase):
    def admission(self, query, *, prioritize=True):
        full = pg_fts._build_tsquery(query, prioritize=prioritize)
        return pg_fts._build_admission_tsquery(query, full)

    def matches(self, text, query):
        lexemes = analyze_search_text(text).split()
        prefixes = self.admission(query).replace(':*', '').split(' | ')
        return any(word.startswith(prefix) for word in lexemes for prefix in prefixes)

    def test_contiguous_han_keeps_emitted_bigrams_only(self):
        for prioritize in (False, True):
            full = pg_fts._build_tsquery('甲乙丙的说明', prioritize=prioritize)
            expected = ' | '.join(term for term in full.split(' | ') if len(term[:-2]) > 1)
            self.assertEqual(self.admission('甲乙丙的说明', prioritize=prioritize), expected)
            self.assertIn('的:*', full)

    def test_intentionally_lost_candidates_only_match_redundant_characters(self):
        query = '甲乙丙的说明'
        # No query bigram, content substring, or title hit in these bodies.
        for body in ('甲', '的', '丙 丁', '明亮'):
            self.assertFalse(self.matches(body, query))
        for body in ('甲乙', '说明', '甲乙丙的说明'):
            self.assertTrue(self.matches(body, query))

    def test_isolated_pure_mixed_and_numeric_terms_still_match(self):
        for query, body in [('铁 与 钙', '铁'), ('铁', '铁'),
                            ('维生素C、铁', '铁'), ('维生素C', '维生素C'),
                            ('维生素C', 'C'), ('甲乙 20mg', '20mg'), ('20mg', '20mg'),
                            ('甲乙 甲', '甲')]:
            with self.subTest(query=query, body=body):
                self.assertTrue(self.matches(body, query))

    def test_compatibility_ideographs_compare_as_the_analyzer_terms(self):
        # U+F902 is indexed as U+8ECA; an isolated U+F902 keeps "車" admitted
        # even though "車" also occurs inside the run "車甲" (and vice versa).
        for query in ('車甲 \uf902', '\uf902甲 車'):
            with self.subTest(query=ascii(query)):
                self.assertIn('車:*', self.admission(query).split(' | '))
                self.assertTrue(self.matches('車', query))
                self.assertTrue(self.matches('\uf902', query))
        # A run spelled with the compatibility form is still a run.
        self.assertNotIn('車:*', self.admission('\uf902甲').split(' | '))
        self.assertIn('車甲:*', self.admission('\uf902甲'))

    def test_neighbor_rule_does_not_infer_semantic_word_boundaries(self):
        self.assertNotIn('铁:*', self.admission('维生素C和铁').split(' | '))
        self.assertIn('和铁:*', self.admission('维生素C和铁'))
        self.assertIn('铁:*', self.admission('维生素C、铁'))

    def test_only_actually_emitted_raw_adjacent_bigrams_remove_characters(self):
        self.assertEqual(pg_fts._build_admission_tsquery('甲乙丙', '甲:* | 丙:*'),
                         '甲:* | 丙:*')
        self.assertEqual(pg_fts._build_admission_tsquery('甲乙丙', '甲乙:* | 甲:* | 丙:*'),
                         '甲乙:* | 丙:*')
        self.assertEqual(pg_fts._build_admission_tsquery('甲 乙', '甲乙:* | 甲:* | 乙:*'),
                         '甲乙:* | 甲:* | 乙:*')
        self.assertEqual(pg_fts._build_admission_tsquery('', ''), '')

    def test_common_questions_keep_index_prefilter_and_full_rank_query(self):
        for query in ('甲乙丙的说明', '奥美拉唑的适应证'):
            c = capture_search(query, source_scope='kb', doc_ids=['d'], prioritize_query_terms=True)
            self.assertIn('gin_ids AS MATERIALIZED', c.sql)
            self.assertEqual(c.params[0], pg_fts._build_tsquery(query, prioritize=True))
            self.assertEqual(c.params[1], self.admission(query))
            self.assertIn('FROM admission_terms', c.sql)
            self.assertIn('query_input.admission_tsquery) AS admission_query', c.sql)
            self.assertIn('FROM rank_terms WHERE chunk_tsv @@ term_query', c.sql)
            self.assertEqual(c.sql.count('%s'), len(c.params))
            patterns = next(p for p in c.params if isinstance(p, list) and p and str(p[0]).startswith('%'))
            self.assertTrue(all(len(p[1:-1]) >= 2 for p in patterns))

    def test_noncoarse_readers_filter_admission_without_changing_rank(self):
        for query, kwargs in [
            ('甲乙', dict(source_scope='case', run_id='r')),
            ('甲乙', dict(source_scope='patient_record', doc_projection_triples=[('d', 'r', 'p')])),
            ('铁', dict(source_scope='kb', doc_ids=['d'])),
        ]:
            c = capture_search(query, **kwargs)
            self.assertEqual(c.sql.count('%s'), len(c.params))
            self.assertEqual(c.params[0], pg_fts._build_tsquery(query))
            self.assertIn(self.admission(query, prioritize=False), c.params)
            if 'WITH query_input' in c.sql:
                self.assertIn('chunk_tsv @@ query_input.admission_tsquery', c.sql)

    def test_like_fallback_boundaries_remain_conservative(self):
        # Mixed, digit and Latin terms are never proven by the index: the
        # narrow scan reads them with a raw superset (or exact LIKE) instead.
        for query in ('甲乙 20mg', '维生素C 20mg'):
            c = capture_search(query, source_scope='kb', doc_ids=['d'])
            scan = c.sql.split('UNION ALL', 2)[2].split(') AS candidate', 1)[0]
            self.assertIn("COALESCE(c.search_text, '') ~ %s", scan)
            self.assertNotIn('chunk_tsv', scan)
            self.assertEqual(c.sql.count('%s'), len(c.params))
