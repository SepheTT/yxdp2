"""Business-neutral acceptance gaps. Existing boundary suites are referenced by manifest."""
from tests.support import test_env  # noqa: F401
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from fastapi import HTTPException
from app.services import kb_service as kb
from app.api.v1.kb import bind_kb, bind_existing_doc_api
from app.schemas.kb import BindExistingDocRequest
from app.retrieval import pg_fts

FIXTURE = Path(__file__).parents[1] / 'fixtures/platform_acceptance/rules.json'


class BindingAcceptance(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.schema = 'binding_' + uuid.uuid4().hex
        self.conn.execute(f'CREATE SCHEMA {self.schema}')
        self.conn.execute(f'SET search_path TO {self.schema}')
        self.addCleanup(self.drop_schema)
        self.conn.execute('CREATE TABLE skills(skill_id text PRIMARY KEY)')
        self.conn.execute('CREATE TABLE kb_documents(doc_id text PRIMARY KEY, source_file_id text)')
        self.conn.execute('CREATE TABLE files(file_id text PRIMARY KEY, lifecycle_status text)')
        self.conn.execute('''CREATE TABLE skill_kb_bindings(
            binding_id text PRIMARY KEY, skill_id text, doc_id text, binding_scope text,
            enabled boolean, priority integer, binding_role text, created_at text,
            UNIQUE(skill_id,doc_id))''')
        self.conn.execute("INSERT INTO skills VALUES('synthetic-skill')")
        self.conn.execute("INSERT INTO kb_documents VALUES('doc-a'),('doc-b'),('doc-c')")
        self.conn.commit()
        self.enterContext(patch('app.services.trigraph_orchestrator._check_graph_domain_drift'))

    def drop_schema(self):
        self.conn.rollback()
        self.conn.execute(f'DROP SCHEMA {self.schema} CASCADE')
        self.conn.commit()

    def rows(self):
        return self.conn.execute('SELECT * FROM skill_kb_bindings ORDER BY doc_id').fetchall()

    def test_duplicate_in_middle_cannot_rollback_earlier_batch_writes(self):
        kb.bind_existing_doc(self.conn, 'synthetic-skill', 'doc-b')
        self.conn.commit()
        result = bind_kb('synthetic-skill', {'doc_ids': ['doc-a', 'doc-b', 'doc-c']}, self.conn, None)
        self.assertEqual(result['data']['bound_count'], 2)
        self.assertEqual(result['data']['skipped_duplicates'], 1)
        self.assertEqual([r['doc_id'] for r in self.rows()], ['doc-a', 'doc-b', 'doc-c'])
        self.assertEqual(self.conn.info.transaction_status, psycopg.pq.TransactionStatus.INTRANS)

    def test_immediate_consecutive_bind_apis_preserve_all_documents(self):
        for doc in ['doc-a', 'doc-b', 'doc-c']:
            data = bind_existing_doc_api('synthetic-skill', BindExistingDocRequest(doc_id=doc), self.conn, None)['data']
            self.assertEqual(next(r for r in self.rows() if r['doc_id'] == doc), data)
        self.assertEqual(len(self.rows()), 3)

    def test_response_is_visible_from_an_independent_connection(self):
        result = bind_existing_doc_api('synthetic-skill', BindExistingDocRequest(doc_id='doc-a'), self.conn, None)['data']
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as observer:
            row = observer.execute(f'SELECT * FROM {self.schema}.skill_kb_bindings WHERE doc_id=%s', ('doc-a',)).fetchone()
            self.assertEqual(row, result)

    def test_concurrent_bind_requests_do_not_overwrite_siblings(self):
        def bind(doc):
            with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as conn:
                conn.execute(f'SET search_path TO {self.schema}')
                return bind_existing_doc_api('synthetic-skill', BindExistingDocRequest(doc_id=doc), conn, None)['data']
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(bind, ['doc-a', 'doc-b', 'doc-c']))
        self.assertEqual({r['doc_id'] for r in results}, {r['doc_id'] for r in self.rows()})

    def test_failed_batch_returns_error_and_rolls_back_partial_writes(self):
        with self.assertRaises(HTTPException):
            bind_kb('synthetic-skill', {'doc_ids': ['doc-a', 'missing']}, self.conn, None)
        self.assertEqual(self.rows(), [])

    def test_missing_insert_and_post_commit_drift_are_errors(self):
        with patch.object(kb, 'execute'), self.assertRaisesRegex(ValueError, 'binding_persistence_failed'):
            kb.bind_existing_doc(self.conn, 'synthetic-skill', 'doc-a')
        expected = kb.bind_existing_doc(self.conn, 'synthetic-skill', 'doc-a')
        self.conn.commit()
        for stored in [None, dict(expected, enabled=False), dict(expected, priority=99)]:
            with self.subTest(stored=stored), patch.object(kb, 'fetch_one', return_value=stored):
                with self.assertRaisesRegex(ValueError, 'binding_persistence_failed'):
                    kb.commit_and_verify_bindings(self.conn, 'synthetic-skill', [expected])

    def test_commit_failure_never_returns_success(self):
        with patch('app.api.v1.kb.commit_and_verify_bindings', side_effect=RuntimeError('commit failed')):
            with self.assertRaisesRegex(RuntimeError, 'commit failed'):
                bind_existing_doc_api('synthetic-skill', BindExistingDocRequest(doc_id='doc-a'), self.conn, None)


class RetrievalAcceptance(unittest.TestCase):
    def test_entity_attribute_top_k_uses_real_postgres_ranking(self):
        data = json.loads(FIXTURE.read_text())
        schema = 'platacc_' + uuid.uuid4().hex
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as conn:
            # Uncommitted schema is rolled back at the end; never touches live projections.
            conn.execute(f'CREATE SCHEMA {schema}')
            cfg = SimpleNamespace(pg_schema=schema)
            with patch.object(pg_fts, 'get_settings', return_value=cfg), patch.object(pg_fts, 'pg_available', return_value=True), patch.object(pg_fts, '_schema_verified', False):
                self.assertTrue(pg_fts.ensure_pg_schema(conn=conn))
                rows = [(1, data['pages'][0]), (2, '组件蓝 | 保存温度 | 低于20度'),
                        (2, '组件绿 | 保存温度 | 低于30度')]
                rows += [(4, f'无关设备{i} 保存温度 维护周期') for i in range(30)]
                for i, (page, text) in enumerate(rows):
                    conn.execute(f'''INSERT INTO {schema}.retrieval_chunks
                        (chunk_id,source_scope,doc_id,doc_title,page_no,chunk_text,chunk_tsv,
                         evidence_text,search_text,lifecycle_status,is_searchable)
                        VALUES(%s,'kb','rules','合成规则',%s,%s,to_tsvector('simple',%s),%s,%s,'active',TRUE)''',
                        (str(i),page,text,text,text,text))
                for query in data['queries']:
                    with self.subTest(query=query['query']):
                        hits = pg_fts.search_retrieval_chunks_fts(query['query'], source_scope='kb',
                            legacy_doc_ids=['rules'], limit=3, conn=conn, query_facet_ranking=True)
                        self.assertTrue(any(query['entity'] in h['text'] and h['page_no']==query['page_no'] for h in hits), hits)
            conn.rollback()


class SyntheticDocumentAcceptance(unittest.TestCase):
    def test_native_parse_retains_every_nonblank_fixture_page(self):
        import fitz
        from app.services.document_parse_orchestrator_service import build_parse_plan, execute_parse_plan
        data = json.loads(FIXTURE.read_text())
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'rules.pdf'
            with fitz.open() as pdf:
                for text in data['pages']:
                    page = pdf.new_page()
                    if text:
                        page.insert_textbox(page.rect + (40, 40, -40, -40), (text + '\n') * 8, fontname='china-s')
                pdf.save(path)
            plan = build_parse_plan(source_path=path, requested_strategy='fast', ocr_transmission_authorized=False)
            parsed = execute_parse_plan(source_path=path, plan=plan, allow_table_page_degradation=True)
        self.assertEqual(parsed.total_pages, 3)
        self.assertEqual(parsed.parse_failed_pages, 0)
        self.assertEqual(parsed.metadata['page_coverage']['missing_page_numbers'], [])
        for page in parsed.pages:
            if page['page_no'] not in data['blank_pages']:
                self.assertTrue(page['text'].strip())

    def test_repository_table_fixture_groups_preserve_source_coordinates(self):
        from app.services.table_prescription_material import prepare_table_prescriptions
        material = prepare_table_prescriptions(FIXTURE.with_name('objects.csv'), file_id='synthetic-table',
            sheet='对象', header_rows=[1], data_start_row=2,
            column_mapping={'对象编号': 'A', '实体': 'B', '属性': 'C'},
            mapping_version='user-table-coordinates/v1', group_key_field='对象编号')
        self.assertEqual([o['row_indices'] for o in material['objects']], [[2, 3], [4]])
        self.assertEqual(material['objects'][0]['rows'][0]['fields']['实体'], '设备甲')
