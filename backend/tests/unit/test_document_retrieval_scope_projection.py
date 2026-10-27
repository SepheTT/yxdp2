"""A narrow scope snapshot preserves eligibility and rolling-schema behavior."""
import unittest

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.services.document_version_scope_service import resolve_document_version_scope


class ScopeProjectionTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        self.addCleanup(self.conn.close)

    def test_scope_fields_and_native_booleans_survive_without_large_payload(self):
        self.conn.execute("""CREATE TEMP TABLE kb_documents (
            doc_id text, active_parse_run_id text, active_retrieval_projection_id text,
            retrieval_tier text, lifecycle_identity text, lifecycle_hash text,
            source_version_state text, default_retrieval_excluded boolean,
            unrelated_document_payload text)""")
        self.conn.execute("""INSERT INTO kb_documents VALUES
            ('canonical','r','p','canonical',NULL,NULL,NULL,NULL,repeat('large payload ',10000)),
            ('derived',NULL,NULL,'approved_derived','identity','hash',NULL,false,NULL),
            ('seed',NULL,NULL,'seed','identity','hash',NULL,false,NULL),
            ('legacy',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL),
            ('superseded','old','old','canonical',NULL,NULL,'superseded',false,NULL),
            ('hidden',NULL,NULL,NULL,NULL,NULL,NULL,true,NULL),
            ('staged',NULL,NULL,NULL,NULL,NULL,'staged',false,NULL)""")
        conn = self.conn
        snapshots = []

        class Capture:
            def cursor(self): return self
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, sql, params):
                self.sql = sql
                self.cur = conn.execute(sql, params)
                return self
            def fetchall(self):
                rows = self.cur.fetchall()
                if 'AS document_state' in self.sql:
                    snapshots.extend(r['document_state'] for r in rows)
                return rows

        ids = ['canonical', 'derived', 'seed', 'legacy', 'superseded', 'hidden', 'staged']
        scope = resolve_document_version_scope(Capture(), ids)
        self.assertEqual(scope.canonical_triples, (('canonical', 'r', 'p'),))
        self.assertEqual(scope.legacy_doc_ids, ('legacy',))
        self.assertEqual(scope.lifecycle_scopes, (
            ('derived', 'approved_derived', 'identity', 'hash'),
            ('seed', 'seed', 'identity', 'hash')))
        self.assertEqual(scope.unknown_doc_ids, ())
        self.assertEqual(len(snapshots), 7)
        self.assertTrue(all(len(state) == 8 for state in snapshots))
        self.assertTrue(all('unrelated_document_payload' not in state for state in snapshots))
        self.assertIsNone(next(s for s in snapshots if s['doc_id'] == 'canonical')['default_retrieval_excluded'])
        self.assertIs(next(s for s in snapshots if s['doc_id'] == 'hidden')['default_retrieval_excluded'], True)
        historical = resolve_document_version_scope(self.conn, ids, historical_doc_ids=['hidden', 'superseded', 'staged'])
        self.assertIn(('superseded', 'old', 'old'), historical.canonical_triples)
        self.assertIn('hidden', historical.legacy_doc_ids)
        self.assertNotIn('staged', historical.legacy_doc_ids)

    def test_absent_additive_columns_keep_legacy_scope(self):
        self.conn.execute("""CREATE TEMP TABLE kb_documents (
            doc_id text, active_parse_run_id text, unrelated_document_payload text)""")
        self.conn.execute("INSERT INTO kb_documents VALUES ('legacy',NULL,'payload'), ('canonical','run','payload')")
        scope = resolve_document_version_scope(self.conn, ['legacy', 'canonical', 'absent'])
        self.assertEqual(scope.legacy_doc_ids, ('legacy',))
        self.assertEqual(scope.canonical_pairs, (('canonical', 'run'),))
        self.assertEqual(scope.canonical_triples, ())
        self.assertEqual(scope.unknown_doc_ids, ('absent',))
