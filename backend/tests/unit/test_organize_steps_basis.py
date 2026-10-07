"""#742: persisted creation policy, 36-page native loop, and evidence boundaries."""
from tests.support import test_env  # noqa: F401
import copy
import json
import time
import uuid
from types import SimpleNamespace
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime import read_skill_kb_section_tool as reader
from tests.unit import test_document_organize_route as fixture
TITLE, _tool_call = fixture.TITLE, fixture._tool_call


class OrganizeStepsBasisPG(unittest.TestCase):
    setUpClass = classmethod(fixture.DocumentOrganizePG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.DocumentOrganizePG.tearDownClass.__func__)
    connection = fixture.DocumentOrganizePG.connection
    setUp = fixture.DocumentOrganizePG.setUp
    guide = fixture.DocumentOrganizePG.guide
    draft = fixture.DocumentOrganizePG.draft
    assets = fixture.DocumentOrganizePG.assets
    context = fixture.DocumentOrganizePG.context

    def test_new_version_inherits_host_budget(self):
        with self.connection() as conn:
            _, _, version = self.draft(conn)
            policy = json.loads(version['agent_policy_json'])
            self.assertNotIn('max_steps', policy)
            self.assertNotIn('timeout_seconds', policy)
            self.assertFalse(policy['allow_code_execution'])
            self.assertEqual(runtime._resolve_tool_runtime_max_steps(policy), 300)
            self.assertEqual(runtime._resolve_tool_runtime_max_steps({'max_steps':10}), 10)

    def run_book(self, *, step_limit=None, input_limit=60000, expire_after=None):
        texts = [f'第{i:02d}章：合成药{i:02d}，推荐用法{i}mg。' + '合成原文。'*210 for i in range(1,37)]
        # Make each read deliver exactly one whole page.
        width = max(map(len, texts))
        texts = [t.ljust(width, '。') for t in texts]
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid, did, version = self.draft(conn)
            run, ids = self.assets(conn, fid, did, version, texts=texts, page_start=1)
            policy = json.loads(version['agent_policy_json'])
            if step_limit is not None:
                policy['max_steps'] = step_limit
            hit = conn.execute('SELECT *,kb_chunk_id AS chunk_id FROM kb_chunks WHERE kb_chunk_id=%s',(ids[0],)).fetchone()
            hit.update(doc_title=TITLE, text=texts[0])
            search_bundle = SimpleNamespace(candidates=(hit,), trace={'provider':{'provider':'synthetic'}},
                receipt={'retrieval_status':'complete'},limitations=())
            seen, deliveries = [], []
            now = [time.monotonic()]
            from app.services.tool_loop_budget import ToolLoopBudget
            def clock_budget(settings, *, started):
                now[0] = started
                return ToolLoopBudget(settings, started=started, clock=lambda:now[0])
            def model(messages, tools, **kwargs):
                seen.append(copy.deepcopy(messages))
                if tools and {s['function']['name'] for s in tools} == {'append_table_rows'}:
                    # Reserved closing is a result round, with no read schemas.
                    tools = []
                if len(seen) == 1:
                    return {'tool_calls':[_tool_call('search_skill_kb', dict(query='超说明书用药'))]}
                if len(seen) == 2:
                    search = json.loads([m['content'] for m in messages if m['role']=='tool'][-1])
                    self.assertTrue(search['results'][0]['source_ref'])
                    self.assertEqual(search['results'][0]['content'],texts[0])
                    return {'tool_calls':[_tool_call(reader.NAME, dict(document_name=TITLE, page_no=1, max_chars=width))]}
                last = json.loads([m['content'] for m in messages if m['role']=='tool'][-1])
                if tools and last.get('error') == 'table_submit_required':
                    return {'tool_calls':[_tool_call('append_table_rows', dict(start_row=0,
                        columns=['药品'], rows=[], no_entries_reason='合成旧格式测试：本批无新增行，最终JSON另行验证'))]}
                reads = [json.loads(m['content']) for m in messages if m['role']=='tool' and 'reading_progress' in m['content']]
                p = reads[-1]
                self.assertTrue(p['ok'], p)
                delivered_by_ref = {r['source_ref']:r for r in deliveries}
                delivered_by_ref.update({r['source_ref']:r for read in reads for r in read['results'] if 'content' in r})
                deliveries[:] = list(delivered_by_ref.values())
                if tools and expire_after and len(deliveries) == expire_after:
                    now[0] += 781
                if tools and p['continuation']:
                    return {'tool_calls':[_tool_call(reader.NAME, dict(continuation=p['continuation'], max_chars=width))]}
                rows = [dict(cells={'药品':r['content'][:24]}, basis=[dict(source_ref=r['source_ref'], quote=r['content'])]) for r in deliveries]
                # Reference exists, but quote was never delivered; fake ref is also rejected.
                rows += [dict(cells={'药品':'未交付'},basis=[dict(source_ref=deliveries[0]['source_ref'],quote='编造9999mg')]),
                         dict(cells={'药品':'伪编号'},basis=[dict(source_ref='forged',quote=texts[-1])])]
                return {'content':json.dumps(dict(columns=['药品'],rows=rows),ensure_ascii=False)}
            cfg = replace(self.settings, storage_root=Path(tmp), sandbox_staged_dir=Path(tmp),
                          skill_tool_loop_max_input_tokens=input_limit)
            with patch('app.services.document_retrieval_gateway.search',return_value=search_bundle), \
                 patch('app.services.tool_loop_budget.ToolLoopBudget',side_effect=clock_budget), \
                 patch.object(runtime,'get_settings',return_value=cfg), patch.object(runtime,'stage_input_files',return_value=Path(tmp)), \
                 patch.object(runtime,'cleanup_staged_dir'), patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('no sandbox')), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                result = runtime.run_tool_runtime_agent(run_id=run, system_prompt=version['system_prompt'],user_input='顺序整理全书，不遗漏',
                    bound_files=[], agent_policy=policy, version_meta=version,
                    run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True),host_conn=conn)
            self.assertEqual(result['status'],'success',result.get('error'))
            self.assertEqual(result['trace']['reading_progress'],result['output_object']['reading_progress'])
            statuses = [r['status'] for r in result['output_object']['rows']]
            self.assertEqual(statuses, ['已核对依据']*len(deliveries)+['需人工']*2)
            self.assertIn('basis',seen[0][0]['content'])
            self.assertIn('逐字',seen[0][0]['content'])
            book = load_workbook(result['artifacts'][0]['stored_path'])
            return result, deliveries, seen, list(book.sheetnames), [list(s.values) for s in book]

    def test_36_page_loop_reaches_last_page(self):
        result, delivered, seen, sheets, _ = self.run_book()
        self.assertEqual([r['page_no'] for r in delivered],list(range(1,37)))
        self.assertEqual(len(seen),74)
        self.assertTrue(result['output_object']['reading_progress'][0]['complete'])
        self.assertNotIn('tool_loop_max_steps_reached',result['warnings'])

    def test_legacy_step_cap_explicitly_exports_unread_range(self):
        result, delivered, seen, sheets, values = self.run_book(step_limit=10)
        self.assertEqual([r['page_no'] for r in delivered],list(range(1,6)))
        self.assertIn('未读完：第5页之后',result['output'])
        self.assertEqual(result['output_object']['reading_progress'][0]['next_page_no'],6)
        self.assertIn('阅读范围',sheets)
        self.assertIn('未读完：第5页之后',str(values))

    def test_input_cap_preserves_unread_range(self):
        result, delivered, _, sheets, values = self.run_book(input_limit=5000)
        self.assertLess(len(delivered),36)
        self.assertIn('tool_loop_input_cap_reached',result['warnings'])
        self.assertIn('未读完',result['output'])
        self.assertIn('阅读范围',sheets)

    def test_time_reserve_explicitly_exports_unread_range(self):
        result, delivered, _, sheets, _ = self.run_book(expire_after=9)
        self.assertEqual([r['page_no'] for r in delivered],list(range(1,10)))
        self.assertIn('tool_loop_time_cap_reached',result['warnings'])
        self.assertIn('未读完：第9页之后',result['output'])
        self.assertIn('阅读范围',sheets)

    def test_separate_table_numbering_cannot_precede_page_one(self):
        with self.connection() as conn:
            fid, did, version = self.draft(conn)
            run, ids = self.assets(conn, fid, did, version, page_start=1)
            parse = conn.execute('SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s',(did,)).fetchone()['active_parse_run_id']
            tid = uuid.uuid4().hex
            conn.execute("""INSERT INTO document_tables(document_table_id,parse_run_id,table_id,page_no,page_numbers_json,
                order_index,caption_json,footnote_json,structure_status,parser_backend,table_asset_hash,source_block_ids_json)
                VALUES(%s,%s,%s,35,'[35]',1,'[]','[]','verified','synthetic','hash','[]')""",(tid,parse,tid))
            conn.execute('DELETE FROM document_blocks WHERE parse_run_id=%s AND block_id=(SELECT paragraph_id FROM kb_chunks WHERE kb_chunk_id=%s)',(parse,ids[2]))
            conn.execute('UPDATE kb_chunks SET page_no=35,chunk_order=0,source_ref_json=%s WHERE kb_chunk_id=%s',
                (json.dumps({'table_id':tid,'unit_kind':'table_row'}),ids[2]))
            conn.execute('UPDATE retrieval_chunks SET page_no=35 WHERE chunk_id=%s',(ids[2],))
            conn.execute('UPDATE kb_chunks SET page_order_index=CASE WHEN page_no=35 THEN 4 ELSE page_no END WHERE doc_id=%s',(did,))
            call, _ = self.context(conn,version,run)
            p = call(dict(document_name=TITLE,page_no=1)).payload
            self.assertTrue(p['ok'],p)
            self.assertEqual([r['page_no'] for r in p['results']],[1,2,35])
