"""Patient-record model audits must survive fresh DDL and legacy schema upgrade."""
from tests.support import test_env  # noqa: F401

import os
import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from sqlalchemy import create_engine, text

from app.core import database_pg as db
from app.core.config import get_settings
from app.services.llm_registry_service import record_llm_call_with_policy


class PatientRecordAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ['TEST_PG_DSN']
        test_env.validate_test_pg_dsn(cls.dsn)
        cls.schema = 'prp_audit_' + uuid.uuid4().hex
        url = cls.dsn.replace('postgresql://', 'postgresql+psycopg://', 1)
        cls.admin = create_engine(url)
        with cls.admin.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {cls.schema}'))
        cls.engine = create_engine(url, connect_args={'options': f'-csearch_path={cls.schema}'})
        cls.engine_patch = patch.object(db, 'get_engine', return_value=cls.engine)
        cls.settings_patch = patch.object(db, 'get_settings',
                                          return_value=replace(get_settings(), pg_schema=cls.schema))
        cls.engine_patch.start()
        cls.settings_patch.start()
        try:
            db.init_pg_tables()
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.settings_patch.stop()
        cls.engine_patch.stop()
        cls.engine.dispose()
        with cls.admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {cls.schema} CASCADE'))
        cls.admin.dispose()

    def conn(self):
        return psycopg.connect(self.dsn, options=f'-csearch_path={self.schema}', row_factory=dict_row)

    def assert_audits_written(self):
        with self.conn() as conn:
            for source_kind in ('patient_record', 'patient_record_identity', 'patient_record_pages'):
                call_id = record_llm_call_with_policy(
                    conn, source_kind=source_kind, source_id='offline-version',
                    task_name='patient_record_type_v1', capability='chat',
                    model_name='offline-model', status_code=200)
                self.assertIsNotNone(call_id)
                row = conn.execute('SELECT source_kind,source_id FROM llm_call_audit '
                                   'WHERE audit_call_id=%s', (call_id,)).fetchone()
                self.assertEqual(row, {'source_kind': source_kind, 'source_id': 'offline-version'})

    def test_01_fresh_schema_records_patient_sources(self):
        self.assert_audits_written()

    def test_02_existing_schema_upgrade_is_repeatable(self):
        with self.engine.begin() as conn:
            conn.execute(text('DELETE FROM llm_call_audit WHERE source_kind IN '
                              "('patient_record','patient_record_identity','patient_record_pages')"))
            conn.execute(text('ALTER TABLE llm_call_audit DROP CONSTRAINT ck_llm_call_audit_source_kind'))
            conn.execute(text("""ALTER TABLE llm_call_audit ADD CONSTRAINT ck_llm_call_audit_source_kind
                CHECK (source_kind IN ('review_run','qc_run','chat_session','general_run','admin_test',
                  'sandbox','unknown','document_distillation','agent_runtime_run'))"""))
        db.init_pg_tables()
        db.init_pg_tables()
        self.assert_audits_written()
