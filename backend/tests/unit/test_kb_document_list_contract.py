"""System KB listing must work once the library holds a document (regression: NameError on loads_json)."""
from tests.support import test_env  # noqa: F401

import os
import uuid
import unittest
from dataclasses import replace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from sqlalchemy import create_engine, text

from app.core import database_pg as db
from app.core.config import get_settings
from app.services.kb_service import list_kb_documents


class KbDocumentListContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ["TEST_PG_DSN"]
        test_env.validate_test_pg_dsn(cls.dsn)
        cls.schema = "kb_list_" + uuid.uuid4().hex
        url = cls.dsn.replace("postgresql://", "postgresql+psycopg://", 1)
        cls.admin_engine = create_engine(url)
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {cls.schema}"))
        cls._schema_cleaned = False
        cls.addClassCleanup(KbDocumentListContractTests.tearDownClass.__func__, cls)
        cls.engine = create_engine(url, connect_args={"options": f"-csearch_path={cls.schema}"})
        with patch.object(db, "get_engine", return_value=cls.engine), patch.object(
            db, "get_settings", return_value=replace(get_settings(), pg_schema=cls.schema)
        ):
            db.init_pg_tables()

    @classmethod
    def tearDownClass(cls):
        if cls.__dict__.get("_schema_cleaned", False):
            return
        if engine := getattr(cls, "engine", None):
            engine.dispose()
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {cls.schema} CASCADE"))
        cls.admin_engine.dispose()
        cls._schema_cleaned = True

    def test_listing_with_a_document_exposes_warning_codes(self):
        with psycopg.connect(self.dsn, options=f"-csearch_path={self.schema}", row_factory=dict_row) as conn:
            conn.execute(
                """INSERT INTO kb_documents(doc_id,doc_title,doc_type,upload_status,parse_status,index_status,
                       created_at,kb_tier,visibility_scope,ingest_warning_codes_json)
                   VALUES(%s,'指南','pdf','uploaded','success','success','2026-09-27T00:00:00+00:00',
                          'system','system','["table_page_degraded"]')""",
                ("doc-" + uuid.uuid4().hex,),
            )
            docs = list_kb_documents(conn, user_id="admin-user", role="admin")
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["ingest_warning_codes"], ["table_page_degraded"])


if __name__ == "__main__":
    unittest.main()
