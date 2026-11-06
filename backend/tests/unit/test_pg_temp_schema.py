"""Committed fixtures and failed setup must both release their private schemas."""
from tests.support import test_env  # noqa: F401

import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import psycopg

from tests.support import pg_temp_schema as schemas


class TempSchemaCleanupTests(unittest.TestCase):
    def assert_removed(self, dsn, schema):
        with psycopg.connect(dsn) as conn:
            self.assertIsNone(conn.execute(
                'SELECT 1 FROM pg_namespace WHERE nspname=%s', (schema,)).fetchone())

    def test_committed_data_and_explicit_teardown_are_cleaned_once(self):
        fixture = type('CommittedFixture', (unittest.TestCase,), {})
        original = os.environ['PG_DSN']
        self.addCleanup(fixture.doClassCleanups)
        with patch.object(schemas, 'init_db'):
            schemas.set_up_temp_pg_schema(fixture, prefix='cleanup_commit')
        with psycopg.connect(os.environ['PG_DSN']) as conn:
            conn.execute('CREATE TABLE committed_fixture(value text)')
            conn.execute("INSERT INTO committed_fixture VALUES ('committed')")
        schemas.tear_down_temp_pg_schema(fixture)
        fixture.doClassCleanups()
        self.assertEqual(os.environ['PG_DSN'], original)
        self.assert_removed(original, fixture.schema)

    def test_schema_initialization_failure_still_runs_class_cleanup(self):
        fixture = type('FailedFixture', (unittest.TestCase,), {})
        original = os.environ['PG_DSN']
        self.addCleanup(fixture.doClassCleanups)
        with patch.object(schemas, 'init_db', side_effect=RuntimeError('setup failed')):
            with self.assertRaisesRegex(RuntimeError, 'setup failed'):
                schemas.set_up_temp_pg_schema(fixture, prefix='cleanup_failed')
        fixture.doClassCleanups()
        self.assertEqual(os.environ['PG_DSN'], original)
        self.assert_removed(original, fixture.schema)

    def test_nested_schemas_initialize_and_restore_the_outer_dsn(self):
        outer = type('OuterFixture', (unittest.TestCase,), {})
        inner = type('InnerFixture', (unittest.TestCase,), {})
        original = os.environ['PG_DSN']
        self.addCleanup(outer.doClassCleanups)
        self.addCleanup(inner.doClassCleanups)
        schemas.set_up_temp_pg_schema(outer, prefix='cleanup_outer')
        outer_dsn = os.environ['PG_DSN']
        # Preserve other libpq settings while switching to the inner schema.
        parts = urlsplit(outer_dsn)
        query = parse_qsl(parts.query)
        query = [(key, value + ' -cstatement_timeout=15000' if key == 'options' else value)
                 for key, value in query]
        outer_dsn = urlunsplit(parts._replace(query=urlencode(query, quote_via=quote)))
        os.environ['PG_DSN'] = outer_dsn
        schemas.set_up_temp_pg_schema(inner, prefix='cleanup_inner')
        self.assertEqual(sum(key == 'options' for key, _ in
                             parse_qsl(urlsplit(os.environ['PG_DSN']).query)), 1)
        with psycopg.connect(os.environ['PG_DSN']) as conn:
            self.assertEqual(conn.execute('SELECT current_schema()').fetchone()[0], inner.schema)
            self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()[0], '15s')
            conn.execute('SELECT 1 FROM general_runs LIMIT 1')
        inner.doClassCleanups()
        self.assertEqual(os.environ['PG_DSN'], outer_dsn)
        with psycopg.connect(os.environ['PG_DSN']) as conn:
            self.assertEqual(conn.execute('SELECT current_schema()').fetchone()[0], outer.schema)
            conn.execute('SELECT 1 FROM general_runs LIMIT 1')
        outer.doClassCleanups()
        self.assertEqual(os.environ['PG_DSN'], original)
        self.assert_removed(original, outer.schema)
        self.assert_removed(original, inner.schema)

    def test_full_schema_fixtures_clean_up_when_ddl_setup_fails(self):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        from tests.unit.test_authoring_form_pg import AuthoringFormPGTests
        from tests.unit.test_kb_document_list_contract import KbDocumentListContractTests
        from app.core import database_pg

        for base in (PatientRecordApiTests, AuthoringFormPGTests, KbDocumentListContractTests):
            with self.subTest(fixture=base.__name__):
                fixture = type('Failed' + base.__name__, (base,), {})
                self.addCleanup(fixture.doClassCleanups)
                with patch.object(database_pg, 'init_pg_tables', side_effect=RuntimeError('DDL failed')):
                    with self.assertRaisesRegex(RuntimeError, 'DDL failed'):
                        fixture.setUpClass()
                fixture.doClassCleanups()
                self.assert_removed(os.environ['TEST_PG_DSN'], fixture.schema)
