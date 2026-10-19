"""Structural checks for the materialized scope keys, independent of costing.

EXPLAIN without ANALYZE has no Actual Loops and join choice varies with
statistics, so assert the generated relation and its references instead.
Real result equality and index eligibility live in the PG suite.
"""
import unittest

from tests.unit.test_lexical_index_admission import capture_search, scope_scan_reference


class MaterializedScopeTests(unittest.TestCase):
    def mixed_scope(self):
        return dict(source_scope='kb', require_searchable=True,
                    doc_projection_triples=[('d', 'r', 'p'), ('d', 'r', 'p')],
                    doc_run_pairs=[('d', 'r')],
                    lifecycle_scopes=[('l', 'seed', 'i', 'h'), ('l', 'seed', 'i', 'h')],
                    legacy_doc_ids=['l'], doc_ids=['d'])

    def test_key_sets_are_defined_once_and_referenced_by_key(self):
        c = capture_search('中文条目', **self.mixed_scope())
        sql = c.sql
        self.assertEqual(sql.count('scope_keys AS MATERIALIZED'), 1)
        keys = sql.split('scope_keys AS MATERIALIZED', 1)[1].split('rank_terms AS', 1)[0]
        self.assertEqual(keys.count('FROM unnest('), 5)
        self.assertEqual(keys.count("'projection:'"), 1)
        self.assertEqual(keys.count("'lifecycle:'"), 1)
        self.assertIn(['d'], c.params)  # duplicate requests are normalized once
        rest = sql.split('rank_terms AS', 1)[1]
        self.assertNotIn('SELECT * FROM unnest', rest)
        self.assertNotIn('unnest(%s::text[], %s::text[]', rest)
        titles = rest.split('scope_titles AS', 1)[1].split('frequencies AS', 1)[0]
        self.assertTrue('FROM (SELECT DISTINCT doc_id FROM scope_keys) AS scope' in titles)
        self.assertNotIn('%s::text[]', titles)
        members = rest.split('candidate_rows AS', 1)[1].split('scoped AS', 1)[0].rsplit(') AS candidate', 1)[1]
        self.assertTrue('IN (SELECT member_key FROM scope_keys)' in members)
        self.assertTrue('EXISTS' not in members)
        for column in ['run_id', 'projection_id', 'lifecycle_identity', 'lifecycle_hash']:
            self.assertTrue(f'length(candidate.{column})::text' in members)
        self.assertNotIn('unnest', members)
        self.assertEqual(sql.count('%s'), len(c.params))

    def test_frozen_reference_keeps_parameter_order_for_overlapping_scopes(self):
        kwargs = self.mixed_scope()
        for query in ['中文条目', 'ppi 20mg']:
            c = capture_search(query, **kwargs)
            sql, params = scope_scan_reference(c.sql, c.params, kwargs)
            self.assertEqual(sql.count('%s'), len(params))
            self.assertNotIn('scope_keys', sql)
            self.assertIn('(doc_id, run_id, projection_id) IN', sql)
            self.assertIn('(doc_id, retrieval_tier, lifecycle_identity, lifecycle_hash) IN', sql)
