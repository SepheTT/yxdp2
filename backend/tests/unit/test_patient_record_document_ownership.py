"""M1.1 contracts exercised against isolated schemas in TEST_PG_DSN only."""
from tests.support import test_env  # noqa: F401 -- install isolation before app imports

import os
from dataclasses import replace
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.core import database_pg as db
from app.core.config import get_settings


SOURCES = ('document_ingest_requests', 'document_parse_runs',
           'document_structure_annotations', 'document_structure_repairs')
TABLES = ('documents', 'encounters', 'encounter_identifiers',
          'encounter_identity_confirmations', 'encounter_versions', 'encounter_lifecycle_events',
          'encounter_identity_tasks', 'patient_record_structures', 'encounter_merges',
          'encounter_fact_generations', 'encounter_facts', 'encounter_fact_sources', 'encounter_fact_work_items')


class PatientRecordDocumentOwnershipTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ['TEST_PG_DSN']
        test_env.validate_test_pg_dsn(dsn)
        self.schema = 'prp_m11_' + uuid.uuid4().hex
        url = dsn.replace('postgresql://', 'postgresql+psycopg://', 1)
        self.admin = create_engine(url)
        with self.admin.begin() as c:
            c.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_engine(url, connect_args={'options': f'-csearch_path={self.schema}'})
        self.engine_patch = patch.object(db, 'get_engine', return_value=self.engine)
        self.engine_patch.start()
        settings = replace(get_settings(), pg_schema=self.schema)
        self.settings_patch = patch.object(db, 'get_settings', return_value=settings)
        self.settings_patch.start()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.settings_patch.stop()
        self.engine_patch.stop()
        self.engine.dispose()
        with self.admin.begin() as c:
            c.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        self.admin.dispose()

    def kb(self, c, doc_id='kb-one'):
        c.execute(db.kb_documents.insert().values(doc_id=doc_id, doc_title='fixture', doc_type='pdf',
                  upload_status='success', parse_status='pending', index_status='pending',
                  owner_user_id='u1', created_at='2026-09-26'))

    def file(self, c):
        c.execute(db.files.insert().values(file_id='f1', original_name='fixture.pdf',
                  storage_key='fixtures/f1.pdf', file_sha256='hash', file_size_bytes=10, created_at='2026-09-26'))

    def children(self, c, doc_id):
        c.execute(db.document_ingest_requests.insert().values(request_id='req', source_document_id=doc_id,
                  operation_kind='ensure', created_at='now', updated_at='now'))
        c.execute(db.document_parse_runs.insert().values(parse_run_id='parse', source_document_id=doc_id,
                  source_file_id='f1', source_file_sha256='hash', parse_strategy='fast', parse_status='queued',
                  created_by='u1', created_at='now', updated_at='now'))
        c.execute(db.document_structure_annotations.insert().values(annotation_id='annotation',
                  source_document_id=doc_id, parse_run_id='parse', document_ir_hash='ir', schema_version='v1',
                  ruleset_version='v1', annotation_identity_hash='a', created_at='now', updated_at='now'))
        c.execute(db.document_structure_repairs.insert().values(repair_id='repair', source_document_id=doc_id,
                  source_file_id='f1', source_file_sha256='hash', base_parse_run_id='parse',
                  base_document_ir_hash='ir', raw_artifact_hash='raw', source_item_id='item', source_blocks_json='[]',
                  candidate_hash='c', repair_kind='table', repair_payload_json='{}', source_span_receipts_json='[]',
                  repair_hash='r', created_by='u1', created_at='now'))

    def constraints(self, c):
        return c.execute(text("""SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid), convalidated
            FROM pg_constraint WHERE connamespace=current_schema()::regnamespace
            AND conrelid::regclass::text = ANY(:tables) ORDER BY 1,2"""), {'tables': list(TABLES + SOURCES)}).fetchall()

    def assert_sources(self, c):
        for table in SOURCES:
            rows = c.execute(text("""SELECT confrelid::regclass::text, convalidated FROM pg_constraint
              WHERE conrelid=CAST(:t AS regclass) AND contype='f'
              AND conkey=ARRAY[(SELECT attnum FROM pg_attribute WHERE attrelid=CAST(:t AS regclass)
                               AND attname='source_document_id')]"""), {'t': table}).fetchall()
            self.assertEqual(rows, [('documents', True)], table)
        for table, column in [('kb_chunks', 'doc_id'), ('document_retrieval_projections', 'source_document_id')]:
            self.assertTrue(c.execute(text("""SELECT 1 FROM pg_constraint WHERE conrelid=CAST(:t AS regclass)
              AND confrelid='kb_documents'::regclass AND contype='f'"""), {'t': table}).fetchone())

    def test_fresh_initialization_twice_is_identical(self):
        db.init_pg_tables()
        with self.engine.connect() as c:
            for table in TABLES:
                self.assertIsNotNone(c.execute(text('SELECT to_regclass(:t)'), {'t': table}).scalar())
            before = self.constraints(c)
            self.assert_sources(c)
        db.init_pg_tables()
        with self.engine.connect() as c:
            self.assertEqual(before, self.constraints(c))
            self.assert_sources(c)

    def test_legacy_backfill_preserves_ids_rows_and_switches_all_fks(self):
        # Reconstruct the pre-M1 schema from metadata, without using new migrations.
        legacy = db.MetaData()
        # Later features may reference post-M1 tables; leave out everything that depends on them.
        excluded = set(TABLES)
        while True:
            # FKs to `documents` are rewired below, so they do not make a table post-M1.
            dependent = {t.name for t in db.metadata.tables.values() if t.name not in excluded
                         and t.name not in SOURCES
                         and any(fk.column.table.name in excluded - {'documents'} for fk in t.foreign_keys)}
            if not dependent:
                break
            excluded |= dependent
        for table in db.metadata.tables.values():
            if table.name not in excluded:
                table.to_metadata(legacy)
        for table in legacy.tables.values():
            for fk in list(table.foreign_key_constraints):
                if any(e.target_fullname.startswith('documents.') for e in fk.elements):
                    table.constraints.remove(fk)
                    for e in fk.elements:
                        table.foreign_keys.discard(e)
                        e.parent.foreign_keys.discard(e)
        for table in SOURCES:
            t = legacy.tables[table]
            for fk in list(t.foreign_key_constraints):
                if [e.parent.name for e in fk.elements] == ['source_document_id']:
                    t.constraints.remove(fk)
                    for e in fk.elements:
                        t.foreign_keys.discard(e)
                        e.parent.foreign_keys.discard(e)
            t.append_constraint(db.ForeignKeyConstraint(['source_document_id'], ['kb_documents.doc_id'],
                                name='legacy_' + table + '_source'))
        with self.engine.begin() as c:
            legacy.create_all(c)
            self.kb(c)
            self.kb(c, 'kb-two')
            self.file(c)
            self.children(c, 'kb-one')
            before = {t: c.execute(text(f'SELECT * FROM {t} ORDER BY 1')).fetchall() for t in SOURCES}
            kb_before = c.execute(text('SELECT doc_id,doc_title,doc_type,source_file_id FROM kb_documents ORDER BY 1')).fetchall()
        db.init_pg_tables()
        db.init_pg_tables()
        with self.engine.connect() as c:
            self.assertEqual(c.execute(text('SELECT document_id, owner_kind, created_by FROM documents ORDER BY 1')).fetchall(),
                             [('kb-one', 'knowledge', 'u1'), ('kb-two', 'knowledge', 'u1')])
            self.assert_sources(c)
            self.assertEqual(kb_before, c.execute(text('SELECT doc_id,doc_title,doc_type,source_file_id FROM kb_documents ORDER BY 1')).fetchall())
            for t, rows in before.items():
                self.assertEqual(rows, c.execute(text(f'SELECT * FROM {t} ORDER BY 1')).fetchall(), t)

    def test_kb_insert_upsert_bulk_and_rollback_are_atomic(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            self.kb(c)
            c.execute(text("INSERT INTO kb_documents (doc_id,doc_title,doc_type,upload_status,parse_status,index_status,created_at) VALUES ('bulk1','x','pdf','success','pending','pending','now'),('bulk2','x','pdf','success','pending','pending','now') ON CONFLICT (doc_id) DO NOTHING"))
            c.execute(text("INSERT INTO kb_documents (doc_id,doc_title,doc_type,upload_status,parse_status,index_status,created_at) VALUES ('kb-one','x','pdf','success','pending','pending','now') ON CONFLICT (doc_id) DO UPDATE SET doc_title=excluded.doc_title"))
            self.assertEqual(c.execute(text('SELECT count(*) FROM documents')).scalar(), 3)
            with c.begin_nested() as savepoint:
                self.kb(c, 'rollback')
                savepoint.rollback()
            self.assertEqual(c.execute(text("SELECT count(*) FROM documents WHERE document_id='rollback'")).scalar(), 0)
            with self.assertRaises(IntegrityError), c.begin_nested():
                c.execute(text("DELETE FROM documents WHERE document_id='kb-one'"))
                c.execute(text("SET CONSTRAINTS fk_kb_documents_document IMMEDIATE"))

    def test_skipped_insert_on_other_unique_key_does_not_leave_identity(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            self.file(c)
            c.execute(text("CREATE UNIQUE INDEX prp_test_source_file ON kb_documents(source_file_id) WHERE source_file_id IS NOT NULL"))
            self.kb(c)
            c.execute(text("UPDATE kb_documents SET source_file_id='f1' WHERE doc_id='kb-one'"))
            c.execute(text("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
                upload_status,parse_status,index_status,created_at)
                VALUES ('skipped','x','pdf','f1','success','pending','pending','now')
                ON CONFLICT DO NOTHING"""))
            self.assertEqual(c.execute(text('SELECT document_id FROM documents')).fetchall(), [('kb-one',)])

    def test_encounter_document_can_own_all_four_sources_after_restart(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            c.execute(text("INSERT INTO documents(document_id,owner_kind,created_by,created_at) VALUES ('patient','encounter','u1','now')"))
            self.file(c)
            self.children(c, 'patient')
        db.init_pg_tables()
        with self.engine.connect() as c:
            self.assert_sources(c)
            self.assertEqual(c.execute(text('SELECT count(*) FROM kb_documents')).scalar(), 0)

    def test_nonexistent_document_rejected_by_all_four_sources(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            self.file(c)
            self.kb(c)
            self.children(c, 'kb-one')
            for table in SOURCES:
                with self.subTest(table=table), self.assertRaises(IntegrityError), c.begin_nested():
                    c.execute(text(f"UPDATE {table} SET source_document_id='missing'"))

    def test_kb_delete_retains_old_dependency_restriction_then_cleans_identity(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            self.kb(c)
            c.execute(db.document_ingest_requests.insert().values(request_id='req', source_document_id='kb-one', operation_kind='ensure', created_at='now', updated_at='now'))
            with self.assertRaises(IntegrityError), c.begin_nested():
                c.execute(text("DELETE FROM kb_documents WHERE doc_id='kb-one'"))
            c.execute(text('DELETE FROM document_ingest_requests'))
            c.execute(text("DELETE FROM kb_documents WHERE doc_id='kb-one'"))
            self.assertEqual(c.execute(text('SELECT count(*) FROM documents')).scalar(), 0)

    def test_owner_collision_is_rejected(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            c.execute(text("INSERT INTO documents(document_id,owner_kind,created_at) VALUES ('kb-one','encounter','now')"))
            with self.assertRaises(IntegrityError), c.begin_nested():
                self.kb(c)

    def test_version_pending_identity_lifecycle_and_idempotency_constraints(self):
        db.init_pg_tables()
        with self.engine.begin() as c:
            self.file(c)
            c.execute(text("INSERT INTO documents(document_id,owner_kind,created_at) VALUES ('patient','encounter','now')"))
            insert = """INSERT INTO encounter_versions(version_id,document_id,file_id,file_sha256,uploaded_by,upload_sequence,idempotency_key,created_at)
                      VALUES ('v1','patient','f1','hash','u1',1,'retry','now')"""
            c.execute(text(insert))
            self.assertEqual(c.execute(text('SELECT encounter_id,status,revision FROM encounter_versions')).fetchone(), (None, 'active', 1))
            for statement in ["UPDATE encounter_versions SET status='deleted'", "UPDATE encounter_versions SET revision=0", insert.replace("'v1'", "'v2'")]:
                with self.assertRaises(IntegrityError), c.begin_nested():
                    c.execute(text(statement))
            c.execute(text("UPDATE encounter_versions SET status='voided',revision=2"))
            self.assertEqual(c.execute(text('SELECT count(*) FROM documents')).scalar(), 1)


if __name__ == '__main__':
    unittest.main()
