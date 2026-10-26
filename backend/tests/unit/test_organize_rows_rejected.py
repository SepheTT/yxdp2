"""Run f4f69e34 shape, using only synthetic delivered text."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import load_workbook

from app.services import deep_agent_tool_runtime_service as runtime
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.tool_runtime.run_tool_context import RunToolContext
from tests.unit import test_document_organize_route as fixture


TITLE = '合成药学专家共识·2025版.pdf'
BODY = '(1)合成药的超说明书用途：用于合成情况，推荐持续观察。'
GRADE = '（有效性等级 Class I，推荐等级 Class IIa，证据等级 Category A）'


class OrganizeRowsRejectedTests(unittest.TestCase):
    def setUp(self):
        self.registry = HostReceiptRegistry(request_id='run', run_id='run')
        self.acc = TableRowAccumulator(registry=self.registry, run_id='run')
        self.acc.bind_budget(ToolLoopBudget(SimpleNamespace()), [])

    def hit(self, text, chunk, *, page=2, doc='doc'):
        receipt = self.registry.mint(document_id=doc, document_name=TITLE,
            usage='citation', runtime_owner='tool_runtime', chunk_id=chunk,
            page_no=page, parse_run_id='parse', projection_id='projection',
            excerpt=text, origin_run_id='run')
        return dict(source_ref=receipt.source_ref, content=text, page_no=page,
                    source_chunk_id=chunk, doc_title=TITLE)

    def read(self, *hits):
        payload = dict(ok=True, results=list(hits))
        self.acc.returned('read_skill_kb_section', payload)
        return payload

    def append(self, hit, quote, *, cell='合成内容', page=2):
        return self.acc.append(dict(start_row=len(self.acc.table['rows']) if self.acc.table else 0,
            columns=['内容'], rows=[dict(cells={'内容':cell}, basis=[dict(
                source_ref=hit['source_ref'], quote=quote, page_no=page)])]))

    def test_real_shape_title_typography_is_not_a_forged_document(self):
        hit = self.hit(BODY+GRADE, 'one')
        self.read(hit)
        self.append(hit, BODY+GRADE, cell='《合成药学专家共识（2025版）》第2页')
        self.assertEqual(self.acc.table['rows'][0]['status'], '已核对依据')

    def test_adjacent_units_verbatim_survives_compaction(self):
        # Enough stale original to exceed the no-statistics savings threshold.
        first, second = self.hit('合成背景。'*1200 + BODY, 'body'), self.hit(GRADE, 'grade')
        payload = self.read(first, second)
        self.append(first, BODY+GRADE)
        self.assertEqual(self.acc.table['rows'][0]['status'], '已核对依据')
        messages = [dict(role='tool', content=json.dumps(payload, ensure_ascii=False))]
        self.acc.input_sent(messages)
        self.acc.compact_history(messages, [], {}, force=True)
        self.assertNotIn('content', json.loads(messages[0]['content'])['results'][0])
        self.append(first, BODY+GRADE)
        self.assertEqual(self.acc.table['rows'][1]['status'], '已核对依据')
        self.assertEqual(len(self.acc.table['rows'][0]['basis']), 2)

    def test_actual_long_delivery_and_later_span_are_citable(self):
        text = '合成背景。'*1000 + '已交付的尾部123mg。'
        first = self.hit(text, 'long')
        self.read(first)
        self.append(first, '已交付的尾部123mg。')
        later = self.hit('另一交付片段456mg。', 'long')
        self.read(later)
        self.append(later, later['content'])
        self.assertEqual([r['status'] for r in self.acc.table['rows']], ['已核对依据']*2)

    def test_crossing_separate_reads_or_skipping_units_or_forging_is_rejected(self):
        for shape in ('separate', 'skip', 'reverse', 'wrong_page', 'wrong_doc', 'forged'):
            with self.subTest(shape=shape):
                self.setUp()
                first = self.hit(BODY, 'body')
                second = self.hit(GRADE, 'grade', page=3 if shape=='wrong_page' else 2,
                                  doc='other' if shape=='wrong_doc' else 'doc')
                if shape == 'separate':
                    self.read(first); self.read(second)
                elif shape == 'skip':
                    self.read(first, self.hit('不可跳过的其他正文。', 'middle'), second)
                elif shape == 'reverse':
                    self.read(second, first)
                else:
                    self.read(first, second)
                self.append(first, BODY + (GRADE.replace('Class I，', 'Class III，') if shape=='forged' else GRADE))
                self.assertEqual(self.acc.table['rows'][0]['status'], '需人工')

    def test_wrong_title_year_page_and_source_remain_rejected(self):
        hit = self.hit(BODY+GRADE, 'one')
        self.read(hit)
        for cell in ('《合成药学专家共识（2024版）》第2页', '《其他专家共识（2025版）》第2页',
                     '《合成药学专家共识（2025版）》第999页'):
            self.append(hit, BODY+GRADE, cell=cell)
            self.assertEqual(self.acc.table['rows'][-1]['status'], '需人工')
        self.append({**hit, 'source_ref':'forged'}, BODY+GRADE)
        self.assertEqual(self.acc.table['rows'][-1]['status'], '需人工')

    def test_read_gate_needs_new_rows_or_explicit_no_entries_not_replay(self):
        hit = self.hit(BODY, 'one')
        self.read(hit); self.read(hit)
        self.assertEqual(self.acc.before_read('read_skill_kb_section', {})['error'], 'table_submit_required')
        self.assertIsNone(self.acc.before_read('append_table_rows', {}))
        args = dict(start_row=0, columns=['内容'], rows=[dict(cells={'内容':'合成'},
            basis=[dict(source_ref=hit['source_ref'], quote=BODY)])])
        result = self.acc.append(args); self.acc.returned('append_table_rows', result)
        self.assertIsNone(self.acc.before_read('read_skill_kb_section', {}))
        self.read(hit); self.read(hit)
        self.acc.returned('append_table_rows', self.acc.append(args))
        self.assertIsNotNone(self.acc.before_read('search_skill_kb', {}))
        empty = dict(start_row=1, columns=['内容'], rows=[], no_entries_reason='本次读取为目录，没有相关条目')
        result = self.acc.append(empty)
        self.assertTrue(result['ok'], result)
        self.acc.returned('append_table_rows', result)
        self.assertIsNone(self.acc.before_read('read_skill_kb_section', {}))
        self.assertEqual(len(self.acc.table['rows']), 1)


class OrganizeRowsRuntimePG(unittest.TestCase):
    setUpClass = classmethod(fixture.DocumentOrganizePG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.DocumentOrganizePG.tearDownClass.__func__)
    connection = fixture.DocumentOrganizePG.connection
    setUp = fixture.DocumentOrganizePG.setUp
    guide = fixture.DocumentOrganizePG.guide
    draft = fixture.DocumentOrganizePG.draft
    assets = fixture.DocumentOrganizePG.assets

    def execute_shape(self, *, ignore_gate=False, lose_artifact=False):
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid, did, version = self.draft(conn)
            run, ids = self.assets(conn, fid, did, version,
                texts=['合成背景。'*120 + BODY, GRADE]+[f'合成附录{i}，不含其他条目。' for i in range(22)], page_start=1)
            conn.execute('UPDATE kb_documents SET doc_title=%s WHERE doc_id=%s', (TITLE, did))
            conn.execute('UPDATE kb_chunks SET page_no=2 WHERE doc_id=%s', (did,))
            conn.execute('UPDATE retrieval_chunks SET page_no=2,doc_title=%s WHERE doc_id=%s', (TITLE,did))
            conn.commit()
            first = []
            observations, requests = [], []
            saved = [0]

            def batch():
                rows = [dict(cells={'内容':'《合成药学专家共识（2025版）》第2页'},
                    basis=[dict(source_ref=first[0]['source_ref'], page_no=2, quote=BODY+GRADE)])]
                if saved[0]:
                    rows.append(dict(cells={'内容':'伪造'}, basis=[dict(
                        source_ref=first[0]['source_ref'], page_no=2, quote='未交付剂量9999mg')]))
                return fixture._tool_call('append_table_rows', dict(start_row=saved[0], columns=['内容'], rows=rows))

            def model(messages, tools, **kwargs):
                requests.append(json.loads(json.dumps(messages)))
                returned = [json.loads(m['content']) for m in messages if m['role']=='tool']
                if not returned:
                    return dict(tool_calls=[fixture._tool_call('read_skill_kb_section', dict(document_name=TITLE,page_no=1))])
                last = returned[-1]
                observations.append(last)
                if 'results' in last:
                    if not first:
                        self.assertEqual([r['content'] for r in last['results'][:2]], ['合成背景。'*120 + BODY,GRADE])
                        first.extend(last['results'][:2])
                        return dict(tool_calls=[batch()])
                    if not ignore_gate:
                        return dict(tool_calls=[batch()])
                if last.get('saved_rows') is not None and last.get('ok'):
                    saved[0] = last['saved_rows']
                    if saved[0] >= 3:
                        return dict(content='{"complete":',finish_reason='length')
                if last.get('error') == 'table_submit_required':
                    self.assertTrue(ignore_gate)
                reads = [p for p in returned if p.get('reading_progress')]
                return dict(tool_calls=[fixture._tool_call('read_skill_kb_section',
                    dict(continuation=reads[-1]['continuation']))])

            cfg = replace(self.settings, storage_root=Path(tmp), sandbox_staged_dir=Path(tmp))
            with patch.object(runtime, 'get_settings', return_value=cfg), \
                 patch.object(runtime, 'stage_input_files', return_value=Path(tmp)), \
                 patch.object(runtime, 'cleanup_staged_dir'), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                with patch.object(runtime, '_persist_artifacts', return_value=[]) if lose_artifact else patch.object(
                        runtime, '_persist_artifacts', wraps=runtime._persist_artifacts):
                    result = runtime.run_tool_runtime_agent(run_id=run, system_prompt=version['system_prompt'],
                        user_input='整理合成资料', bound_files=[], agent_policy={'max_steps':60}, version_meta=version,
                        run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True),host_conn=conn)
            self.assertEqual(result['status'], 'success')
            artifact = result['artifacts'][0]
            book = load_workbook(artifact['stored_path'])
            # Same resolver as the existing authenticated download endpoint.
            from app.api.v1.chat import download_artifact
            with patch('app.api.v1.chat.get_conn', return_value=self.connection()), \
                 patch('app.services.run_artifact_service.get_settings',return_value=cfg):
                response = download_artifact(run, artifact['path'], download=1,
                    current_user=SimpleNamespace(user_id=self.user,role='admin'))
            self.assertEqual(Path(response.path).read_bytes(), Path(artifact['stored_path']).read_bytes())
            self.assertIn('attachment', response.headers['content-disposition'])
            return result, book, observations, requests

    def test_cross_unit_truncation_exports_downloadable_excel(self):
        result, book, _, requests = self.execute_shape()
        self.assertEqual([r['status'] for r in result['output_object']['rows']], ['已核对依据','已核对依据','需人工'],
                         result['trace']['evidence_floor'])
        self.assertEqual(result['output_object']['completion']['reason'], 'output_truncated')
        self.assertEqual(book['整理状态']['B2'].value, 3)
        self.assertIn('阅读范围', book.sheetnames)
        # Far below the request ceiling the history is sent as is: rewriting it would
        # only recompute the provider's cached prefix. Pressured compaction is unit-tested.
        self.assertFalse(any(s['tool']=='table_context_compaction' for s in result['trace']['steps']))
        self.assertFalse(any('previously_delivered_original' in str(m) for request in requests for m in request))

    def test_model_ignoring_reminders_cannot_read_24_times_ahead(self):
        result, book, observations, _ = self.execute_shape(ignore_gate=True)
        good_reads = [p for p in observations if p.get('results')]
        self.assertEqual(len(good_reads), 3)  # one saved read plus at most two outstanding
        self.assertTrue(any(p.get('error')=='table_submit_required' for p in observations))
        self.assertEqual(len(result['output_object']['rows']), 1)
        self.assertEqual(result['output_object']['completion']['status'], 'partial')
        self.assertEqual(book['整理状态']['B2'].value, 1)

    def test_failed_persistence_cannot_publish_success(self):
        with self.assertRaisesRegex(runtime.DeepAgentError, 'structured_table_artifact_missing'):
            self.execute_shape(lose_artifact=True)
