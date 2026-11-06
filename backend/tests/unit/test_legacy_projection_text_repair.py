"""R2: real SQL on temporary test-DB tables, fake Qdrant, real reading checks."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.services import document_source_reading_service as reading
from app.services.source_qa_failure import failure_notice
from backend.tests.unit.test_document_source_reading_service import _context, _scope, _resolver, _row, _query_meta
from scripts.ops import repair_legacy_projection_text as repair


class VectorCopy:
    def __init__(self, payloads):
        self.payloads = copy.deepcopy(payloads)
        self.writes = []

    def read(self, rows):
        return {r['kb_chunk_id']: copy.deepcopy(self.payloads[r['kb_chunk_id']]) for r in rows}

    def restore(self, row):
        self.writes.append(row['kb_chunk_id'])
        self.payloads[row['kb_chunk_id']]['text'] = row['evidence_text']


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        self.addCleanup(self.conn.close)
        # Temporary tables shadow application tables; no application data is touched.
        self.conn.execute('CREATE TEMP TABLE files(file_id text, lifecycle_status text)')
        self.conn.execute('CREATE TEMP TABLE kb_documents(doc_id text, source_file_id text, '
                          'active_parse_run_id text, active_retrieval_projection_id text)')
        columns = ('doc_id', 'projection_id', 'projection_write_token', 'source_unit_id',
                   'text_hash', 'evidence_text_hash', 'search_text_hash', 'evidence_text',
                   'search_text', 'chunk_text')
        common = ', '.join(name + ' text' for name in columns)
        self.conn.execute('CREATE TEMP TABLE kb_chunks(kb_chunk_id text, parse_run_id text, ' + common + ')')
        self.conn.execute('CREATE TEMP TABLE retrieval_chunks(chunk_id text, run_id text, '
                          'source_scope text, chunk_tsv tsvector, updated_at timestamptz, ' + common + ')')
        self.conn.commit()
        self.vector = VectorCopy({})

    def insert(self, table, row):
        self.conn.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(
            sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, row)),
            sql.SQL(',').join(sql.Placeholder() for _ in row)), list(row.values()))

    def seed(self, *, text=' \t140mg \n', search=None, chunk_id='chunk-1', doc_id='doc-1',
             vector_truncate=False):
        search = search or '规格\n' + text
        canonical = dict(kb_chunk_id=chunk_id, doc_id=doc_id, parse_run_id='parse-1',
                         projection_id='projection-1', projection_write_token='writer-1',
                         source_unit_id='source-' + chunk_id, evidence_text=text, chunk_text=text,
                         search_text=search, evidence_text_hash=reading._text_hash(text),
                         text_hash=reading._text_hash(text), search_text_hash=reading._text_hash(search))
        pg = {key: value for key, value in canonical.items() if key not in {'kb_chunk_id', 'parse_run_id'}}
        pg.update(chunk_id=chunk_id, run_id='parse-1', source_scope='kb',
                  evidence_text=text.strip()[:6000], chunk_text=text.strip()[:6000],
                  search_text=search.strip()[:12000])
        payload = {key: value for key, value in pg.items()
                   if key not in {'evidence_text', 'search_text', 'chunk_text'}}
        payload['text'] = text[:1200] if vector_truncate else text
        payload['unrelated'] = 'preserved'
        self.insert('files', dict(file_id=doc_id, lifecycle_status='active'))
        self.insert('kb_documents', dict(doc_id=doc_id, source_file_id=doc_id,
                    active_parse_run_id='parse-1', active_retrieval_projection_id='projection-1'))
        self.insert('kb_chunks', canonical)
        self.insert('retrieval_chunks', pg)
        self.vector.payloads[chunk_id] = payload
        self.conn.commit()
        return canonical

    def run_repair(self, execute=False):
        self.conn.rollback()
        output = io.StringIO()
        with redirect_stdout(output):
            status = repair.run(self.conn, self.vector, execute=execute)
        return status, [json.loads(line) for line in output.getvalue().splitlines()]

    def pg(self, chunk_id='chunk-1'):
        row = self.conn.execute('SELECT * FROM retrieval_chunks WHERE chunk_id=%s', (chunk_id,)).fetchone()
        self.conn.rollback()
        return row

    def read_candidate(self, canonical, text):
        row = _row(text=canonical['evidence_text'])
        candidate = reading._raw_candidate_from_row(context=_context(), exact=_scope().canonical_scopes[0],
                                                    row=row, unit_ref='candidate-1')
        candidate['text'] = text
        return reading.revalidate_query_candidates_before_model(
            self.conn, question='规格', candidates=[candidate],
            retrieval_meta=_query_meta('规格', [candidate]), context=_context(),
            authorization_context=SimpleNamespace(session_id='session-1'),
            resolve_fn=_resolver, fetch_fn=lambda *args: [row])

    def test_scan_repair_reread_and_second_scan_zero(self):
        canonical = self.seed()
        with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'query_candidate_changed'):
            self.read_candidate(canonical, self.pg()['evidence_text'])
        status, output = self.run_repair()
        self.assertEqual(status, 0)
        self.assertEqual(output[-1]['affected_documents'], 1)
        self.assertEqual(output[-1]['affected_chunks'], 1)
        self.assertEqual(self.pg()['evidence_text'], canonical['evidence_text'].strip())
        self.assertFalse(self.vector.writes)
        status, output = self.run_repair(execute=True)
        self.assertEqual(status, 0)
        self.assertEqual(output[0]['status'], 'repaired')
        pg = self.pg()
        self.assertEqual(pg['evidence_text'], canonical['evidence_text'])
        self.assertEqual(pg['search_text'], canonical['search_text'])
        self.assertEqual(reading._text_hash(pg['evidence_text']), pg['evidence_text_hash'])
        self.assertEqual(reading._text_hash(pg['search_text']), pg['search_text_hash'])
        self.assertEqual(self.read_candidate(canonical, pg['evidence_text'])[0]['text'], canonical['evidence_text'])
        # Genuine edits are still rejected by the unchanged production reader.
        with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'query_candidate_changed'):
            self.read_candidate(canonical, pg['evidence_text'].replace('140', '150'))
        status, output = self.run_repair(execute=True)
        self.assertEqual(status, 0)
        self.assertEqual(output[-1]['affected_chunks'], 0)
        self.assertFalse(self.vector.writes)

    def test_long_payload_repaired_without_vectors_or_identity_changes(self):
        canonical = self.seed(text=' 原文' * 2500 + '\n', vector_truncate=True)
        before = copy.deepcopy(self.vector.payloads['chunk-1'])
        self.assertEqual(self.run_repair()[1][-1]['qdrant_chunks'], 1)
        self.assertEqual(self.run_repair(execute=True)[0], 0)
        self.assertEqual(self.pg()['chunk_text'], canonical['evidence_text'][:6000])
        before['text'] = canonical['evidence_text']
        self.assertEqual(self.vector.payloads['chunk-1'], before)
        self.assertEqual(self.run_repair()[1][-1]['affected_chunks'], 0)

    def test_changed_text_and_hashes_are_blocked_while_other_documents_repair(self):
        for field, value in [('evidence_text', '被改动的正文'), ('evidence_text_hash', 'sha256:bad')]:
            with self.subTest(field=field):
                canonical = self.seed(chunk_id=field, doc_id=field)
                self.conn.execute(sql.SQL('UPDATE retrieval_chunks SET {}=%s WHERE chunk_id=%s').format(
                    sql.Identifier(field)), (value, field))
                self.conn.commit()
        self.seed(chunk_id='good', doc_id='good')
        status, output = self.run_repair(execute=True)
        self.assertEqual(status, 1)
        self.assertEqual(output[-1]['failed_documents'], 2)
        self.assertEqual(output[-1]['repaired_documents'], 1)
        self.assertEqual(self.pg('good')['evidence_text'], canonical['evidence_text'])
        self.assertEqual(self.pg('evidence_text')['evidence_text'], '被改动的正文')
        self.assertEqual(self.pg('evidence_text_hash')['evidence_text_hash'], 'sha256:bad')

    def test_corrupt_canonical_or_qdrant_identity_never_repaired(self):
        canonical = self.seed()
        pg = self.pg()
        payload = self.vector.payloads['chunk-1']
        for field in ('evidence_text_hash', 'search_text_hash'):
            with self.assertRaisesRegex(repair.RepairError, 'canonical_hash_invalid'):
                repair.inspect_chunk({**canonical, field: 'bad'}, pg, payload)
        with self.assertRaisesRegex(repair.RepairError, 'qdrant_identity_changed'):
            repair.inspect_chunk(canonical, pg, {**payload, 'projection_id': 'another'})
        with self.assertRaisesRegex(repair.RepairError, 'qdrant_text_not_legacy'):
            repair.inspect_chunk(canonical, pg, {**payload, 'text': '伪造'})

    def test_scan_enforces_read_only_transaction(self):
        self.seed()
        def forbidden_write(rows):
            # PG permits writes to temporary tables even in read-only transactions.
            # DDL in the permanent test schema must fail before creating anything.
            self.conn.execute('CREATE TABLE public.r2_read_only_guard_probe(value integer)')
        self.vector.read = forbidden_write
        status, output = self.run_repair()
        self.assertEqual(status, 1)
        self.assertEqual(output[0]['reason'], 'ReadOnlySqlTransaction')
        self.assertEqual(self.pg()['evidence_text'], '140mg')

    def test_failed_document_does_not_stop_next_and_does_not_log_exception_text(self):
        self.seed(doc_id='a', chunk_id='a')
        self.seed(doc_id='b', chunk_id='b')
        original = self.vector.read
        def read(rows):
            if rows[0]['doc_id'] == 'a':
                raise RuntimeError('private connection secret')
            return original(rows)
        self.vector.read = read
        status, output = self.run_repair(execute=True)
        self.assertEqual(status, 1)
        self.assertEqual(output[-1]['repaired_documents'], 1)
        self.assertNotIn('private', json.dumps(output))

    def test_partial_qdrant_success_pg_rollback_converges_on_rerun(self):
        canonical = self.seed(text=' 原文' * 2500 + '\n', vector_truncate=True)
        restore = self.vector.restore
        def disconnect_after_write(row):
            restore(row)
            raise OSError('connection lost after payload write')
        self.vector.restore = disconnect_after_write
        self.assertEqual(self.run_repair(execute=True)[0], 1)
        self.assertNotEqual(self.pg()['evidence_text'], canonical['evidence_text'])
        self.assertEqual(self.vector.payloads['chunk-1']['text'], canonical['evidence_text'])
        self.vector.restore = restore
        self.assertEqual(self.run_repair(execute=True)[0], 0)
        self.assertEqual(self.run_repair()[1][-1]['affected_chunks'], 0)

    def test_imports_checkout_code(self):
        root = Path(__file__).resolve().parents[3]
        self.assertTrue(Path(reading.__file__).resolve().is_relative_to(root))
        self.assertTrue(Path(repair.__file__).resolve().is_relative_to(root))

    def test_qdrant_client_updates_only_text_with_wait_and_checks_http_status(self):
        client = repair.QdrantCopy(SimpleNamespace(vector_backend='qdrant', qdrant_url='http://localhost',
                                                  qdrant_collection='test'))
        with patch('app.retrieval.vector_qdrant._qdrant_request', return_value=(200, {'status': 'ok'})) as request:
            client.restore(dict(kb_chunk_id='chunk-1', evidence_text=' 原文\n'))
        method, url, body = request.call_args.args
        self.assertEqual(method, 'POST')
        self.assertTrue(url.endswith('/points/payload?wait=true'))
        self.assertEqual(set(body), {'payload', 'points'})
        self.assertEqual(body['payload'], {'text': ' 原文\n'})
        with patch('app.retrieval.vector_qdrant._qdrant_request', return_value=(503, {'error': 'private'})):
            with self.assertRaisesRegex(repair.RepairError, '^qdrant_request_failed$'):
                client.restore(dict(kb_chunk_id='chunk-1', evidence_text=' 原文\n'))


class FailureStageTests(unittest.TestCase):
    def test_reading_consistency_and_answer_verification_have_distinct_notices(self):
        for stage in ('retrieving', 'supplementing', 'reading'):
            got = failure_notice('DocumentSourceReadingError:query_candidate_changed', {'stage': stage})
            self.assertEqual(got['kind'], 'reading_consistency')
            self.assertIn('本次没有作答', got['message'])
            self.assertIn('请联系管理员', got['message'])
        for code, stage in [('query_candidate_changed', 'verifying'), ('citation_changed', 'reading'),
                            ('source_qa_answer_invalid', 'verifying'), ('commit_source_unit_changed', 'verifying')]:
            got = failure_notice(code, {'stage': stage})
            self.assertEqual(got['kind'], 'verification')
            self.assertEqual(got['message'], '回答或引用未通过核验，本次没有发布答案。请稍后重试，或缩小资料范围、把问题拆开再问。')


if __name__ == '__main__':
    unittest.main()
