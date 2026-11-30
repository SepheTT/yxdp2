from copy import deepcopy
import hashlib
from io import BytesIO
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from openpyxl import load_workbook

from app.services.authoring_workspace_document import _reader_text, project_author_result, read_author_result
from app.services import general_run_knowledge_source_service as saved_sources
from app.services import ordinary_file_material as materials
from app.services.chat_artifact_service import validate_knowledge_grounding
from app.services.common_result_exit_service import verify_submission
from app.services.check_result_completion import derive
from app.services.skill_result_view_service import author_runs_workbook, author_view, completion_view
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_runtime.ordinary_file_authoring import FileRuntime
from app.services.tool_runtime.ordinary_file_delivery import NAME, OrdinaryFileDelivery
from app.services.tool_runtime.ordinary_file_submission import coverage, not_found_labels, report_gaps, submit
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudget
from app.services.workspace_material_binding import KEY


class FileTransportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, '手册.txt')
        lines = ['首段原文。', '正文完整窗。' * 1000, '末段原文。']
        raw = '\n\n'.join(lines).encode()
        path.write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        units = tuple(materials.MaterialUnit(f'p{n}', n, {'kind': 'paragraph'}, text)
                      for n, text in enumerate(lines, 1))
        self.material = materials.Material('file', sha, path.name, path,
            {'kind': 'extracted_file', 'format': 'txt'}, units, ())
        self.manifest = self.material.manifest()
        self.registry = HostReceiptRegistry(request_id='request', run_id='run')
        self.reader = OrdinaryFileDelivery(self.material, self.manifest, self.registry, check_access=lambda: None)
        self.delivery = DocumentDelivery(self.registry, None, [])
        self.version = {'skill_version_id': 'v1'}
        self.shape = dict(kind='row', fields=[dict(key='item', label='整理项', type='cited_text')])
        for name in ('app.services.knowledge_source_projection_service._receipt_seal_secret',
                     'app.services.tool_runtime.ordinary_file_delivery._receipt_seal_secret'):
            mock = patch(name, return_value=b'offline-test-secret')
            mock.start()
            self.addCleanup(mock.stop)

    def observe(self, payload, role='tool'):
        self.delivery.input_sent([{'role': role, 'content': json.dumps(payload, ensure_ascii=False)}])

    def cite(self, item, length=None):
        text = item['text'][:length]
        return dict(source_ref=item['source_ref'], start=item['start'], end=item['start'] + len(text), quote=text)

    def test_prepared_returned_and_actually_sent_are_distinct(self):
        packet = self.reader.read({})
        first, second, *other = packet['windows']
        first_citation = self.cite(first)
        row = lambda cite: dict(cells={'item': '汇总结论'}, citations=[cite])
        self.assertEqual(coverage(self.reader)['delivered'], 0)
        self.delivery.returned(NAME, packet)
        self.observe(packet, role='user')
        output = submit(self.reader, {'rows': [row(first_citation)]}, version=self.version, shape=self.shape)
        self.assertEqual(output['output_object']['units'][0]['state'], 'manual_required')
        self.assertEqual(output['knowledge_grounding']['sources'], [])
        second_piece = dict(second, text=second['text'][:20] + '截断')
        self.observe(dict(packet, windows=[first, second_piece]))
        shorter = self.cite(second, 12)
        output = submit(self.reader, {'rows': [row(first_citation), row(shorter), row(self.cite(second))]},
                        version=self.version, shape=self.shape)
        result = output['output_object']
        self.assertEqual([unit['state'] for unit in result['units']], ['verified', 'verified', 'manual_required'])
        self.assertEqual(result['completion']['status'], 'incomplete')
        self.assertEqual([unit['state'] for unit in result['coverage']['units']], ['delivered', 'partial', 'not_delivered'])
        self.assertNotIn('cells', result['units'][2])
        self.assertTrue(verify_submission(output, run_id='run', version_id='v1', original_input=self.manifest, check_input=True))
        second_source = output['knowledge_grounding']['sources'][1]
        self.assertEqual(second_source['excerpt'], shorter['quote'])
        self.assertIsNone(second_source['document_id'])
        self.assertIsNone(second_source['page_no'])
        self.assertIsNotNone(validate_knowledge_grounding(output['knowledge_grounding']))
        changed = deepcopy(output)
        changed['output_object']['units'][0]['cells']['item'] = '替换结果'
        self.assertFalse(verify_submission(changed, run_id='run', version_id='v1'))
        self.observe(packet)
        self.assertEqual(coverage(self.reader)['delivered'], 3)

    def test_cursor_and_stable_result_anchors_are_bound_to_exact_material(self):
        units = tuple(materials.MaterialUnit(f'p{n}', n, {'kind': 'paragraph'}, '正文' * 1500)
                      for n in range(1, 11))
        material = materials.Material(self.material.file_id, self.material.file_sha256, self.material.name, self.material.path,
            self.material.identity, units, ())
        reader = OrdinaryFileDelivery(material, material.manifest(), self.registry, check_access=lambda: None)
        packet = reader.read({}, window_chars=16500)
        self.assertLessEqual(sum(len(item['text']) for item in packet['windows']), 16000)
        self.assertEqual(len(packet['windows']), 5)
        continuation = reader.read({'cursor': packet['next_cursor']})
        self.assertEqual([item['ordinal'] for item in continuation['windows']], [6, 7, 8, 9, 10])
        self.assertIsNone(continuation['next_cursor'])
        other = HostReceiptRegistry(request_id='other', run_id='other')
        other_reader = OrdinaryFileDelivery(material, material.manifest(), other, check_access=lambda: None)
        with self.assertRaisesRegex(ValueError, 'ordinary_file_cursor_invalid'):
            other_reader.read({'cursor': packet['next_cursor']})
        first = packet['windows'][0]
        for value in [packet, continuation]:
            self.delivery.returned(NAME, value)
            self.observe(value)
        content = lambda text: {'sections': [{'key': 'body', 'paragraphs': [{'sentences': [
            {'text': text, 'citations': [self.cite(first, 8)]}]}]}]}
        section_shape = dict(kind='sections', sections=[dict(key='body', title='正文')])
        left = submit(reader, content('整理内容。'), version=self.version, shape=section_shape)['output_object']
        right = submit(reader, content('更新表述。'), version=self.version, shape=section_shape)['output_object']
        self.assertEqual(left['units'][0]['unit_id'], right['units'][0]['unit_id'])
        self.assertEqual(left['completion']['status'], 'complete')
        with self.assertRaisesRegex(ValueError, 'ordinary_file_submission_invalid'):
            submit(reader, {'kind': 'text'}, version=self.version, shape=section_shape)

    def test_download_requires_origin_manifest_seal_and_current_file_access(self):
        packet = self.reader.read({})
        self.delivery.returned(NAME, packet)
        self.observe(packet)
        citation = self.cite(packet['windows'][0])
        result = submit(self.reader, {'rows': [{'cells': {'item': '整理内容。'}, 'citations': [citation]}]},
                        version=self.version, shape=self.shape)
        grounding = result['knowledge_grounding']
        receipt, = grounding['sources']
        recovered = HostReceiptRegistry(request_id='restore', run_id='run').restore_public(receipt)
        self.assertEqual(recovered.to_public(), receipt)
        from app.services import workspace_material_binding as bindings

        declaration = dict(adapter='document-file', policy='per_run', author_hash='a' * 64, shape_hash='b' * 64)
        binding = dict(schema_version='workspace_material_binding/v1', adapter='document-file', actor_id='author', run_id='run',
            skill_id='skill', version_id='v1', purpose='studio_eval', private={'manifest': self.manifest})
        run = dict(run_id='run', user_id='author', skill_id='skill', skill_version_id='v1', run_purpose='studio_eval',
                   options_json={KEY: binding}, skill_version_snapshot_json={KEY: declaration})
        args = dict(run_id='run', source_ref=citation['source_ref'], user_id='author', role='member')
        with patch.object(saved_sources, 'check_object_read_access', return_value=None) as acl, \
             patch.object(saved_sources, 'fetch_one', return_value={'trace_json': {'knowledge_grounding': grounding}}), \
             patch.object(bindings, 'saved_row', return_value=run), \
             patch.object(materials, 'open_material', return_value=self.material) as reopen:
            conn = object()
            resolved = saved_sources.resolve_general_run_knowledge_source(conn, **args)
            self.assertEqual(resolved.file_path, self.material.path)
            self.assertEqual(resolved.to_meta()['file_unit_ordinal'], 1)
            reopen.assert_called_once_with(conn, file_id='file', user_id='author')
            acl.return_value = 'not_found'
            with self.assertRaisesRegex(ValueError, saved_sources.ERR_RUN_NOT_FOUND):
                saved_sources.resolve_general_run_knowledge_source(conn, **args)
            acl.return_value = None
            reopen.side_effect = HTTPException(403, 'file_forbidden')
            with self.assertRaisesRegex(ValueError, saved_sources.ERR_SOURCE_ACCESS_DENIED):
                saved_sources.resolve_general_run_knowledge_source(conn, **args)
            reopen.side_effect = None
            receipt['file_locator']['ordinal'] = 2
            with self.assertRaisesRegex(ValueError, saved_sources.ERR_SOURCE_UNAVAILABLE):
                saved_sources.resolve_general_run_knowledge_source(conn, **args)

    def test_pdf_keeps_both_literal_excerpts_from_one_delivered_window(self):
        text = '第一条用于测试。第二条也是原文。'
        unit = materials.MaterialUnit('chunk', 1, dict(kind='chunk', page_no=1,
            evidence_text_hash=hashlib.sha256(text.encode()).hexdigest()), text)
        identity = dict(exact=dict(doc_id='doc', active_parse_run_id='parse',
            active_projection_id='projection', retrieval_tier='canonical'))
        material = materials.Material('file', self.material.file_sha256, '测试.pdf', self.material.path,
            identity, (unit,), ())
        reader = OrdinaryFileDelivery(material, material.manifest(), self.registry, check_access=lambda: None)
        packet = reader.read({})
        self.delivery.returned(NAME, packet)
        self.observe(packet)
        first, second = '第一条', '第二条'
        item, = packet['windows']
        rows = [dict(cells={'item': quote}, citations=[dict(source_ref=item['source_ref'],
            start=text.index(quote), end=text.index(quote) + len(quote), quote=quote)]) for quote in (first, second)]
        result = submit(reader, {'rows': rows}, version=self.version, shape=self.shape)
        receipts = result['knowledge_grounding']['sources']
        self.assertIsNotNone(validate_knowledge_grounding(result['knowledge_grounding']))
        self.assertEqual([receipt['excerpt'] for receipt in receipts], [first, second])
        self.assertEqual(len({receipt['source_ref'] for receipt in receipts}), 2)
        self.assertEqual([receipt['sent_window'] for receipt in receipts], [[0, len(text)]] * 2)
        registry = HostReceiptRegistry(request_id='restore', run_id='run')
        for receipt in receipts:
            self.assertEqual(registry.restore_public(receipt).to_public(), receipt)

    def test_row_labels_and_positions_are_normalized_without_weakening_source_checks(self):
        packet = self.reader.read({})
        self.delivery.returned(NAME, packet)
        self.observe(packet)
        first, second, *_ = packet['windows']
        shape = dict(kind='row', fields=[dict(key='item', label='整理项', type='cited_text'),
                                        dict(key='position', label='位置', type='text')])
        claim = dict(source_ref=first['source_ref'], quote=first['text'])
        result = submit(self.reader, {'rows': [
            dict(cells={'整理项': '取原文', '位置': 1}, citations=[claim]),
            dict(cells=['取该段', '第二段'], citations=[dict(source_ref=second['source_ref'], quote='正文完整窗。')]),
            dict(cells={'整理项': '未知字段', '错误列': '第1段'}, citations=[claim]),
        ]}, version=self.version, shape=shape)
        rows = result['output_object']['units']
        self.assertEqual([row['state'] for row in rows], ['verified', 'verified', 'blocked'])
        self.assertEqual(rows[0]['cells'], {'item': '取原文', 'position': '1'})
        repeated, = rows[1]['citations']
        self.assertTrue(repeated['repeated_in_source'])
        self.assertEqual(repeated['start'], second['start'])

    def runtime(self, shape):
        version = dict(self.version, output_schema={'author_shape': shape})
        runtime = FileRuntime(self.material, self.manifest, version=version, run_id='run', check_access=lambda: None)
        packet = runtime.read_next({})
        runtime.returned(NAME, packet, {})
        runtime.observer.input_sent([{'role': 'tool', 'content': json.dumps(packet)}])
        return runtime, self.cite(packet['windows'][0])

    def run_file(self, handler, *, capacity, total, logic_notes='', readback=False):
        runtime = FileRuntime(self.material, self.manifest, version={**self.version, 'output_schema': {'author_shape': self.shape}},
                              run_id='run', check_access=lambda: None)
        runtime.version['logic_notes'] = logic_notes
        budget = ToolLoopBudget(SimpleNamespace())
        budget.total_token_budget, budget.max_input, budget.max_total_input = True, capacity, total
        calls = []

        def model(messages, tools, **kwargs):
            self.assertIs(ACTIVE_TOOL_LOOP_BUDGET.get(), budget)
            calls.append(messages)
            packets = [json.loads(message['content']) for message in messages if message['role'] == 'tool']
            args = handler(packets, messages)
            if 'rows' not in args and 'sections' not in args:
                if usage := args.get('usage'):
                    reserved = budget.reserve_attempt(budget.payload(messages, tools, kwargs))
                    budget.input_sent(messages)
                    budget.record_usage(reserved, usage)
                return args
            return {'tool_calls': [dict(id='submit', type='function', function=dict(name='submit_file_result',
                arguments=json.dumps(args, ensure_ascii=False)))]}

        result = runtime.run(prompt='整理主资料。', budget=budget, call_model=model, kwargs={'max_tokens': 128},
                             steps=[], cancelled=lambda: False, progress=lambda *args: None)
        if readback:
            run = dict(run_id='run', skill_version_id='v1', status=result['status'], output=result['output'],
                       output_object_json=result['output_object'], trace_json={**result['trace'],
                           'knowledge_grounding': result['knowledge_grounding']})
            return read_author_result(run, {'private': {'manifest': self.manifest}}, self.material), calls
        return result['output_object'], calls

    def test_budget_stops_before_next_send_and_keeps_verified_result(self):
        def respond(packets, _messages):
            packet, = packets
            self.assertTrue(packet['has_more'])
            return {'rows': [dict(cells={'item': '首段'}, citations=[self.cite(packet['windows'][0])])]}

        result, calls = self.run_file(respond, capacity=4000, total=4000)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['completion'], dict(status='incomplete', stop_reason='cumulative_input_cap'))
        self.assertIn('未完成：用量上限', report_gaps(result))
        self.assertEqual(result['units'][0]['cells'], {'item': '首段'})
        self.assertEqual(result['coverage']['units'][-1]['state'], 'not_delivered')

    def test_retry_contains_only_submission_and_receipt(self):
        good = None
        def respond(packets, messages):
            nonlocal good
            if packets:
                packet, = packets
                self.assertFalse(packet['has_more'])
                citation = self.cite(packet['windows'][0])
                good = {'rows': [dict(cells={'item': '首段'}, citations=[citation])]}
                return {'rows': [dict(cells={'unknown': '首段'}, citations=[citation])]}
            repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
            self.assertIn('submission', repair)
            self.assertEqual(repair['receipt']['needs_review'], 1)
            self.assertNotIn(self.material.units[1].text, json.dumps(messages, ensure_ascii=False))
            good['rows'][0]['replaces'] = repair['receipt']['rejected'][0]['rejected_id']
            return good

        result, calls = self.run_file(respond, capacity=30000, total=40000)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['completion']['status'], 'complete')
        self.assertEqual(result['coverage']['delivered'], 3)

    def test_large_material_passes_only_the_new_windows_and_previous_result(self):
        previous, windows = [], []

        def respond(packets, messages):
            packet, = packets
            batch = packet['windows']
            keys = [(item['unit_key'], item['start']) for item in batch]
            self.assertFalse(set(keys) & set(windows))
            if windows:
                carry = json.loads(messages[1]['content'].split('\n上批结果：', 1)[1])
                self.assertEqual(carry, {'rows': previous})
            windows.extend(keys)
            item = batch[0]
            previous.append(dict(cells={'item': f'结果 {len(windows)}'}, citations=[self.cite(item, 6)]))
            return {'rows': previous}

        result, calls = self.run_file(respond, capacity=4000, total=30000)
        self.assertEqual(len(calls), 2)
        self.assertEqual(windows, [('p1', 0), ('p2', 0), ('p2', 4000), ('p3', 0)])
        self.assertEqual(result['completion']['status'], 'complete')
        self.assertEqual(len(result['units']), 2)

    def test_same_count_later_batch_keeps_both_verified_rows_on_readback(self):
        def respond(packets, _messages):
            packet, = packets
            window = packet['windows'][0]
            return {'rows': [dict(cells={'item': window['unit_key']}, citations=[self.cite(window, 3)])]}

        result, calls = self.run_file(respond, capacity=4000, total=30000, readback=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['state'], 'done')
        self.assertEqual([(row['values']['item'], row['state']) for row in result['table_rows']],
                         [('p1', 'done'), ('p2', 'done')])
        self.assertEqual(len(result['refs']), 2)

    def test_rejected_early_row_survives_later_batch_and_format_gets_immediate_repair(self):
        for bad_field in ('cells', 'citations'):
            repairs = []
            rejected = None

            def respond(packets, messages):
                nonlocal rejected
                if not packets:
                    repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
                    repairs.append(repair['has_more'])
                    self.assertEqual('source_windows' in repair, bad_field == 'citations')
                    rejected = repair['receipt']['rejected'][0]['rejected_id']
                    if bad_field == 'citations':
                        return {'rows': [dict(cells={'item': '仍缺出处'}, citations=[], replaces=rejected)]}
                    return {'rows': []}
                packet, = packets
                row = dict(cells={'item': '首段' if packet['has_more'] else '末段'},
                           citations=[self.cite(packet['windows'][0], 3)])
                if packet['has_more']:
                    row[bad_field] = {'wrong': '首段'} if bad_field == 'cells' else []
                elif rejected is not None:
                    pending = messages[1]['content'].split('\n仍待核对：', 1)[1].split('\n', 1)[0]
                    self.assertEqual(json.loads(pending), [dict(rejected_id=rejected, key='row')])
                return {'rows': [row]}

            with self.subTest(bad_field=bad_field):
                result, calls = self.run_file(respond, capacity=4000, total=30000, readback=True)
                self.assertEqual(repairs, [True])
                self.assertEqual(len(calls), 3)
                self.assertEqual(result['state'], 'done')
                self.assertEqual([(row['values'], row['state']) for row in result['table_rows']],
                                 [({}, 'manual_required'), ({'item': '末段'}, 'done')])

    def test_bad_correction_does_not_make_an_accepted_partial_row_unfinished(self):
        self.shape = dict(kind='row', fields=[dict(key=key, label=key, type='cited_text')
                                              for key in ('first', 'second')])

        def respond(packets, _messages):
            if not packets:
                return {'rows': '坏掉的修正'}
            packet, = packets
            return {'rows': [dict(cells={'first': '已核对', 'second': '缺出处'},
                                  citations={'first': [self.cite(packet['windows'][0], 3)], 'second': []})]}

        result, calls = self.run_file(respond, capacity=12000, total=30000)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['completion'], {'status': 'complete'})
        row, = result['units']
        self.assertEqual(row['cells'], {'first': '已核对'})
        self.assertEqual(row['cell_claims']['second']['state'], 'manual_required')

    def section_result(self, key, window):
        return dict(key=key, paragraphs=[dict(sentences=[dict(text=key, citations=[self.cite(window, 3)])])])

    def test_multi_batch_sections_can_omit_or_leave_covered_section_empty(self):
        self.shape = dict(kind='sections', sections=[dict(key=key, title=key) for key in ('body', 'notes')])
        for keep_empty in (False, True):
            def respond(packets, _messages):
                packet, = packets
                window = packet['windows'][0]
                if packet['has_more']:
                    return {'sections': [self.section_result('body', window)]}
                sections = [dict(key='body', paragraphs=[])] if keep_empty else []
                return {'sections': [*sections, self.section_result('notes', window)]}

            with self.subTest(keep_empty=keep_empty):
                result, calls = self.run_file(respond, capacity=4200, total=30000, readback=True)
                self.assertEqual(len(calls), 2)
                self.assertEqual(result['state'], 'done')
                self.assertEqual(result['sections'], {'body': 'body', 'notes': 'notes'})

    def test_missing_section_at_end_is_repaired_against_merged_body(self):
        self.shape = dict(kind='sections', sections=[dict(key=key, title=key) for key in ('body', 'notes')])
        for repaired in (True, False):
            def respond(packets, messages):
                if packets:
                    return {'sections': [self.section_result('body', packets[0]['windows'][0])]}
                repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
                missing, = repair['receipt']['rejected']
                self.assertEqual((missing['section_key'], missing['reasons']), ('notes', ['empty_section']))
                if not repaired:
                    return {'sections': []}
                window = next(window for window in repair['source_windows'] if window['ordinal'] == 3)
                return {'sections': [self.section_result('notes', window)]}

            with self.subTest(repaired=repaired):
                result, calls = self.run_file(respond, capacity=30000, total=40000, readback=True)
                self.assertEqual(len(calls), 2)
                self.assertEqual(result['state'], 'done' if repaired else 'not_checked')
                self.assertEqual(result['sections'], {'body': 'body', 'notes': 'notes' if repaired else '待人工核对。'})

    def test_section_repair_can_omit_or_leave_verified_section_empty(self):
        self.shape = dict(kind='sections', sections=[dict(key=key, title=key) for key in ('body', 'notes')])
        for keep_empty in (False, True):
            def respond(packets, messages):
                if packets:
                    return {'sections': [self.section_result('body', packets[0]['windows'][0]),
                        dict(key='notes', paragraphs=[dict(sentences=[dict(text='notes', citations=[])])])]}
                repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
                window = next(window for window in repair['source_windows'] if window['ordinal'] == 3)
                notes = self.section_result('notes', window)
                notes['paragraphs'][0]['replaces'] = repair['receipt']['rejected'][0]['rejected_id']
                sections = [dict(key='body', paragraphs=[])] if keep_empty else []
                return {'sections': [*sections, notes]}

            with self.subTest(keep_empty=keep_empty):
                result, calls = self.run_file(respond, capacity=30000, total=40000, readback=True)
                self.assertEqual(len(calls), 2)
                self.assertEqual(result['state'], 'done')
                self.assertEqual(result['sections'], {'body': 'body', 'notes': 'notes'})

    def test_truncated_final_batch_cannot_promote_earlier_absence_on_readback(self):
        absence = dict(cells={'item': '未找到'}, citations=[])

        for truncated in (True, False):
            def respond(packets, _messages):
                packet, = packets
                if not packet['has_more']:
                    if truncated:
                        return {'tool_calls': [{'function': {'name': 'submit_file_result'}}], 'finish_reason': 'length'}
                    return {'rows': [absence]}
                verified = dict(cells={'item': '首段'}, citations=[self.cite(packet['windows'][0], 3)])
                return {'rows': [verified, absence]}

            with self.subTest(truncated=truncated):
                result, calls = self.run_file(respond, capacity=4300, total=30000,
                                             logic_notes='未找到时写“未找到”。', readback=True)
                self.assertEqual(len(calls), 2)
                first, second = result['table_rows']
                self.assertEqual(first['values']['item'], '首段')
                if truncated:
                    self.assertEqual(second['state'], 'manual_required')
                    self.assertEqual(second['values'], {})
                    self.assertNotIn('coverage_note', second)
                else:
                    self.assertEqual(second['values'], {'item': '未找到'})
                    self.assertIn('已读完全部可核原文', second['coverage_note'])

    def test_missing_citations_or_missing_tool_get_sent_source_and_repair_context(self):
        for first in ({'rows': [dict(cells={'item': '首段原文。'})]},
                      {'rows': [dict(cells={'item': '首段原文。'}, citations=[])]},
                      {'content': '首段原文。'}, {'tool_calls': None}, {'rows': []}):
            def respond(packets, messages):
                if packets:
                    return first
                repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
                if first.get('content'):
                    self.assertEqual(repair['previous_reply'], first['content'])
                window = next(window for window in repair['source_windows'] if window['text'] == '首段原文。')
                row = dict(cells={'item': window['text']}, citations=[self.cite(window)])
                if rejected_id := repair['receipt']['rejected'][0].get('rejected_id'):
                    row['replaces'] = rejected_id
                return {'rows': [row]}

            with self.subTest(first=first):
                result, calls = self.run_file(respond, capacity=30000, total=40000)
                self.assertEqual(len(calls), 2)
                self.assertEqual(result['completion']['status'], 'complete')

    def test_repair_recovers_matching_original_from_an_earlier_batch(self):
        def respond(packets, messages):
            if packets:
                packet, = packets
                if packet['has_more']:
                    window = packet['windows'][0]
                    return {'rows': [dict(cells={'item': '首段'}, citations=[self.cite(window, 3)])]}
                self.assertNotIn('p1', [window['unit_key'] for window in packet['windows']])
                return {'rows': [dict(cells={'item': '首段原文。'}, citations=[])]}
            repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
            self.assertEqual(repair['source_windows'][0]['text'], '首段原文。')
            window = repair['source_windows'][0]
            self.assertEqual(window['ordinal'], 1)
            return {'rows': [dict(cells={'item': '首段原文。'}, citations=[self.cite(window)],
                                  replaces=repair['receipt']['rejected'][0]['rejected_id'])]}

        result, calls = self.run_file(respond, capacity=4000, total=30000)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result['completion']['status'], 'complete')
        self.assertEqual([unit['cells']['item'] for unit in result['units']], ['首段', '首段原文。'])

    def test_later_section_submission_retains_verified_sentence_from_mixed_paragraph(self):
        runtime, citation = self.runtime(dict(kind='sections', sections=[dict(key='body', title='正文')]))
        earlier = dict(text='前段', citations=[citation])
        later = dict(text='末段', citations=[dict(source_ref=ref, quote=window['text'])
                     for ref, window in runtime.registry.delivery_windows.items() if window['text'] == '末段原文。'])

        def submission(*sentences):
            return dict(sections=[dict(key='body', paragraphs=[dict(sentences=list(sentences))])])

        self.assertEqual(runtime.submit(submission(earlier, dict(text='无出处', citations=[])))['needs_review'], 1)
        self.assertEqual(runtime.submit(submission(later))['confirmed'], 1)
        units = runtime.finish()['output_object']['units']
        self.assertEqual([sentence['text'] for unit in units for sentence in unit['sentences'] if 'text' in sentence],
                         ['前段', '末段'])
        self.assertEqual(units[0]['sentences'][1]['state'], 'manual_required')

    def test_withdrawal_clears_only_named_rejection_and_keeps_verified_sentence(self):
        shape = dict(kind='sections', sections=[dict(key='body', title='正文'), dict(key='notes', title='备注')])
        runtime, citation = self.runtime(shape)
        submitted = {'sections': [dict(key='body', paragraphs=[dict(sentences=[
            dict(text='已核对', citations=[citation]), dict(text='无出处', citations=[]),
        ])]), dict(key='notes', paragraphs=[dict(sentences=[dict(text='缺出处', citations=[])])])]}
        body, notes = runtime.submit(submitted)['rejected']
        missing_id = max(body['rejected_id'], notes['rejected_id']) + 1
        self.assertFalse(runtime.submit({'sections': [], 'withdrawn': [body['rejected_id'], missing_id]})['ok'])
        self.assertFalse(runtime.submit({'sections': [dict(key='notes', paragraphs=[dict(
            sentences=[dict(text='备注', citations=[citation])], replaces=body['rejected_id'])])]})['ok'])
        result = runtime.finish()['output_object']
        self.assertEqual([unit['state'] for unit in result['units']], ['manual_required', 'manual_required'])
        self.assertTrue(runtime.submit({'sections': [], 'withdrawn': [body['rejected_id']]})['ok'])
        result = runtime.finish()['output_object']
        self.assertEqual([unit['state'] for unit in result['units']], ['verified', 'manual_required'])
        self.assertEqual(result['completion']['status'], 'incomplete')
        self.assertTrue(runtime.submit({'sections': [dict(key='notes', paragraphs=[dict(
            sentences=[dict(text='备注', citations=[citation])], replaces=notes['rejected_id'])])]})['ok'])
        result = runtime.finish()['output_object']
        self.assertEqual(result['completion']['status'], 'complete')
        self.assertEqual([unit['sentences'][0]['text'] for unit in result['units']], ['已核对', '备注'])

    def test_final_provider_usage_over_cap_preserves_verified_row_and_reports_stop(self):
        def respond(packets, _messages):
            window = packets[0]['windows'][0]
            args = {'rows': [dict(cells={'item': '首段'}, citations=[self.cite(window, 3)])]}
            return {'tool_calls': [dict(id='submit', type='function', function=dict(name='submit_file_result',
                arguments=json.dumps(args)))], 'usage': {'prompt_tokens': 12001, 'completion_tokens': 20}}

        result, calls = self.run_file(respond, capacity=9000, total=12000)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['coverage']['delivered'], 3)
        self.assertEqual(result['units'][0]['state'], 'verified')
        self.assertEqual(result['completion'], dict(status='incomplete', stop_reason='cumulative_input_cap'))
        self.assertIn('未完成：用量上限', report_gaps(result))

    def test_zero_rows_at_the_cap_exports_run_status_and_reason(self):
        def respond(_packets, _messages):
            self.fail('a request cannot fit in the run budget')

        result, calls = self.run_file(respond, capacity=9000, total=500)
        self.assertEqual(calls, [])
        version = {'output_schema': {'author_shape': self.shape}}
        author = project_author_result(version, {'output_object': result})
        view = completion_view(author_view(author), result, completion=derive(result, status='success'))
        self.assertEqual(view['table_rows'], [])
        exported = author_runs_workbook([dict(run_id='run', parent_run_id=None, created_at='2026-11-29T12:34:00',
            skill_version_id='v1', version_label='V1', author_result_json=author, reader_view=view)], {})
        with BytesIO(exported) as blob:
            book = load_workbook(blob)
            self.addCleanup(book.close)
            _, status = list(book.active.values)
        self.assertEqual(status[:2], ('2026-11-29 12:34', '未完成'))
        self.assertIsNone(status[2])
        self.assertTrue(any('用量上限' in cell for cell in status[3:] if isinstance(cell, str)), status)

    def test_result_receipt_names_missing_extra_and_invalid_field_types(self):
        runtime, citation = self.runtime(self.shape)
        receipt = runtime.submit({'rows': [dict(cells=cells, citations=[citation]) for cells in (
            {'unexpected': '值'}, {'item': {'nested': '值'}}, ['错误宽度', '多余值'], {'item': [True]})]})
        first, second, third, fourth = [item['details'][0] for item in receipt['rejected']]
        self.assertEqual((first['missing_keys'], first['extra_keys']), (['item'], ['unexpected']))
        self.assertEqual((second['field'], second['received_type']), ('item', 'dict'))
        self.assertEqual((third['received_type'], third['expected']), ('list', '每行使用一个字段键对象，多行分别放入 rows'))
        self.assertEqual((fourth['field'], fourth['received_type']), ('item', 'list'))
        example = receipt['example']['rows'][0]
        self.assertEqual(example['cells'], {'item': '<字段文本>'})
        self.assertNotIn(citation['quote'], json.dumps(receipt, ensure_ascii=False))
        self.assertTrue(runtime.submit({'rows': [dict(cells={'item': '修正'}, citations=[citation])]})['confirmed'])
        self.assertNotIn('example', runtime.submit({'rows': [dict(cells={'item': '修正'}, citations=[citation])]}))

    def test_repair_keeps_verified_cells_when_a_neighbor_source_still_fails(self):
        shape = dict(kind='row', fields=[dict(key=key, label=key, type='cited_text')
                                         for key in ('first', 'middle', 'last')])
        runtime, citation = self.runtime(shape)
        bad = dict(citation, quote='无法在原文核对')
        cells = {'first': '已核对首栏', 'middle': '首轮未核对', 'last': '已核对末栏'}
        receipt = runtime.submit({'rows': [dict(cells=cells,
            citations={'first': [citation], 'middle': [bad], 'last': [citation]})]})
        rejected = receipt['rejected'][0]
        self.assertEqual([issue['field'] for issue in rejected['details']
                          if issue['code'] == 'field_source_needs_review'], ['middle'])
        retry = runtime.submit({'rows': [dict(cells=dict(cells, first='修正时无出处的首栏', middle='已经核实的中栏'),
            citations={'first': [bad], 'middle': [citation], 'last': [citation]}, replaces=rejected['rejected_id'])]})
        self.assertEqual((retry['confirmed'], retry['needs_review']), (1, 0))
        row = runtime.finish()['output_object']['units'][0]
        self.assertEqual(row['cells'], dict(cells, middle='已经核实的中栏'))
        self.assertFalse(row.get('reasons'))

    def test_nested_rows_are_split_in_order_and_sources_remain_required(self):
        runtime, citation = self.runtime(self.shape)
        invalid_citation = dict(citation, quote='无法核对')
        receipt = runtime.submit({'rows': [
            dict(cells=[['首段原文'], ['第二行']], citations=[citation]),
            dict(cells=[{'item': '无法核对'}, {'item': '第四行'}], citations=[invalid_citation]),
        ]})
        self.assertEqual((receipt['confirmed'], receipt['needs_review'], receipt['normalized']), (1, 3, True))
        self.assertEqual([item['index'] for item in receipt['rejected']], [2, 3, 4])
        self.assertEqual(receipt['rejected'][0]['details'][0]['code'], 'row_source_not_matched')
        self.assertEqual(receipt['example']['rows'][0]['cells'], {'item': '<字段文本>'})
        units = runtime.finish()['output_object']['units']
        self.assertEqual([row['cells']['item'] for row in units if 'cells' in row], ['首段原文'])
        self.assertTrue(all(row['normalized'] for row in units))

    def test_four_nested_rows_use_only_uniquely_matching_quotes(self):
        shape = dict(kind='row', fields=[dict(key=key, label=key, type='cited_text')
                                         for key in ('item', 'literal', 'location')])
        runtime, first = self.runtime(shape)
        last = next(dict(source_ref=ref, quote=window['text'])
                    for ref, window in runtime.registry.delivery_windows.items() if window['text'] == '末段原文。')
        ambiguous = dict(first, quote='原文', start=2, end=4)
        cells = [dict(item=label, literal=value, location='资料正文') for label, value in (
            ('第一项', '首段原文'), ('第二项', '未标注'), ('第三项', '末段原文'), ('第四项', '原文。'))]
        receipt = runtime.submit({'rows': [dict(cells=cells, citations=[first, ambiguous, last])]})
        # Both full quotes include the fourth row's generic value.
        self.assertEqual(receipt['confirmed'], 0)
        withdrawn = [row['rejected_id'] for row in receipt['rejected']]
        cells[-1]['literal'] = '另一值'
        receipt = runtime.submit({'rows': [dict(cells=cells, citations=[first, ambiguous, last])],
                                  'withdrawn': withdrawn})
        self.assertEqual((receipt['confirmed'], receipt['needs_review']), (2, 2))
        units = runtime.finish()['output_object']['units']
        self.assertEqual([[cite['quote'] for cite in row['citations']] for row in units],
                         [[first['quote']], [], [last['quote']], []])

    def test_not_found_is_author_declared_and_needs_all_delivered_text_with_no_gaps(self):
        version = dict(self.version, logic_notes='读完整份。原文确实未标时写“未标注”，有缺口注明。')
        absence = {'rows': [dict(cells={'item': '未标注'}, citations=[])]}
        self.assertEqual(not_found_labels(version), {'未标注'})
        self.assertFalse(not_found_labels({'logic_notes': '不要在原文确实未标时写“未标注”。'}))
        for gap, send in ((None, False), ({'kind': 'unmapped_original_unit', 'page_no': 1}, True),
                          ({'kind': 'ocr_page_unreliable', 'page_no': 2}, True), (None, True)):
            with self.subTest(gap=gap, send=send):
                material = replace(self.material, gaps=(gap,) if gap else ())
                registry = HostReceiptRegistry(request_id='request', run_id='run')
                reader = OrdinaryFileDelivery(material, material.manifest(), registry, check_access=lambda: None)
                delivery = DocumentDelivery(registry, None, [])
                packet = reader.read({})
                delivery.returned(NAME, packet)
                if send:
                    delivery.input_sent([{'role': 'tool', 'content': json.dumps(packet)}])
                report = submit(reader, absence, version=version, shape=self.shape)['output_object']
                cited_absence = {'rows': [dict(cells={'item': '未标注'},
                                               citations=[self.cite(packet['windows'][0])])]}
                cited = submit(reader, cited_absence, version=version, shape=self.shape)['output_object']['units'][0]
                if gap or not send:
                    self.assertEqual(report['units'][0]['reasons'], ['coverage_incomplete'])
                    self.assertEqual(cited['reasons'], ['coverage_incomplete'])
                    self.assertNotIn('cells', report['units'][0])
                    self.assertEqual(report['completion']['status'], 'incomplete')
                else:
                    self.assertEqual(report['units'][0]['evidence_status'], 'not_found')
                    self.assertEqual(cited['reasons'], ['not_found_requires_coverage'])
                    self.assertEqual(report['completion']['status'], 'complete')
                    undeclared = submit(reader, absence, version=self.version, shape=self.shape)['output_object']
                    self.assertEqual(undeclared['units'][0]['reasons'], ['source_required'])

    def test_local_unreadable_spot_keeps_cited_result_complete_and_names_the_place(self):
        # R40: a local gap is reported in place; it does not block verified content or publishing.
        for kind in ('unmapped_original_unit', 'ocr_page_unreliable'):
            with self.subTest(kind=kind):
                material = replace(self.material, gaps=({'kind': kind, 'page_no': 1, 'unit_key': 'g'},))
                registry = HostReceiptRegistry(request_id='request', run_id='run')
                reader = OrdinaryFileDelivery(material, material.manifest(), registry, check_access=lambda: None)
                delivery = DocumentDelivery(registry, None, [])
                packets = [reader.read({})]
                while packets[-1]['next_cursor']:
                    packets.append(reader.read({'cursor': packets[-1]['next_cursor']}))
                for packet in packets:
                    delivery.returned(NAME, packet)
                    delivery.input_sent([{'role': 'tool', 'content': json.dumps(packet)}])
                cited = {'rows': [dict(cells={'item': '首段原文'}, citations=[self.cite(packets[0]['windows'][0])])]}
                cited['rows'].append(dict(cells={'item': '未标注'}, citations=[]))
                version = dict(self.version, logic_notes='读完整份。原文确实未标时写“未标注”，有缺口注明。')
                report = submit(reader, cited, version=version, shape=self.shape)['output_object']
                self.assertEqual([unit['state'] for unit in report['units']], ['verified', 'manual_required'])
                self.assertEqual(report['units'][1]['reasons'], ['coverage_incomplete'])
                self.assertEqual(report['completion']['status'], 'complete')
                notices = report_gaps(report)
                self.assertNotIn("此结果暂不能用于发布。", notices)
                self.assertIn('原文第 1 页', notices[0])
                self.assertIn('请对照原件这一处自行核对', notices[0])
                self.assertNotIn('重新解析', notices[0])
                for units in (report['units'], []):
                    with self.subTest(rows=len(units)):
                        text = _reader_text(dict(report, units=units))
                        self.assertIn(notices[0], text)
                        if units:
                            self.assertIn('首段原文', text)
                        else:
                            self.assertIn('本次没有可交付的整理结果', text)
                completion = derive(report, status='success')
                self.assertEqual((completion['state'], completion['pending']), ('complete', []))
                self.assertTrue(all(item['next_step'] == '人工核对' for item in completion['manual']))
                readable_only = derive(dict(report, units=report['units'][:1]), status='success')
                self.assertEqual(readable_only['manual_count'], 0)
                self.assertFalse(readable_only['can_claim_clear'])
                self.assertEqual(project_author_result(self.version | {'output_schema': {'author_shape': self.shape}},
                    dict(output_object=report))['state'], 'done')

    def test_scalar_and_string_list_normalization_leaves_empty_rows_blocked(self):
        shape = dict(self.shape, fields=[*self.shape['fields'],
            dict(key='count', label='数量', type='text'), dict(key='memo', label='备注', type='text')])
        runtime, citation = self.runtime(shape)
        receipt = runtime.submit({'rows': [dict(cells=cells, citations=[citation]) for cells in (
            {'item': ['甲', '乙'], 'count': 1.5, 'memo': '已交代'},
            {'item': '部分字段缺失', 'count': 1.5, 'memo': None},
            {'item': ' ', 'count': None, 'memo': []},
            [['一', '二', '三'], ['甲', '乙', '丙'], ['壹', '贰', '叁']],
        )]})
        self.assertEqual([row['details'][0]['code'] for row in receipt['rejected']], ['empty_fields', 'empty_row', 'nested_cells'])
        self.assertEqual(receipt['rejected'][0]['details'][0]['missing_keys'], ['memo'])
        first = runtime.finish()['output_object']['units'][0]
        self.assertEqual(first['cells'], {'item': '甲、乙', 'count': '1.5', 'memo': '已交代'})
        self.assertTrue(first['normalized'])

    def test_rows_limit_applies_after_splitting_and_bad_envelope_preserves_candidate(self):
        runtime, citation = self.runtime(self.shape)
        row = dict(cells={'item': '原候选'}, citations=[citation])
        self.assertEqual(runtime.submit({'rows': [row]})['confirmed'], 1)
        receipt = runtime.submit({'rows': [dict(cells=[['文本']] * 101, citations=[citation])]})
        self.assertFalse(receipt['ok'])
        self.assertEqual(receipt['rejected'][0]['details'][0]['code'], 'too_many_rows')
        self.assertEqual(runtime.finish()['output_object']['units'][0]['cells'], row['cells'])

    def test_section_receipt_pinpoints_sections_paragraphs_and_sentences(self):
        shape = dict(kind='sections', sections=[dict(key='body', title='正文'), dict(key='notes', title='备注')])
        runtime, citation = self.runtime(shape)
        wrong_order = runtime.submit({'sections': [dict(key=key, paragraphs=[]) for key in ('notes', 'body')]})
        self.assertEqual(wrong_order['rejected'][0]['details'][0]['expected_keys'], ['body', 'notes'])
        receipt = runtime.submit({'sections': [
            dict(key='body', paragraphs=[dict(sentences='嵌套出错'), dict(sentences=[
                dict(text=['甲', '乙'], citations=[citation]),
                dict(text=None, citations=[citation]),
                dict(text=False, citations=[citation]),
                {'text': '缺少出处', 'extra': True},
            ])]),
            dict(key='notes', paragraphs=[]),
        ]})
        paragraph, sentences, empty = receipt['rejected']
        self.assertEqual((paragraph['section_key'], paragraph['details'][0]['paragraph_index']), ('body', 1))
        self.assertEqual([(issue['sentence_index'], issue['code']) for issue in sentences['details']],
                         [(2, 'empty_text'), (3, 'expected_string'), (4, 'unexpected_keys')])
        self.assertEqual(sentences['details'][1]['received_type'], 'bool')
        self.assertEqual(sentences['details'][2]['missing_keys'], ['citations'])
        self.assertEqual(sentences['details'][2]['extra_keys'], ['extra'])
        self.assertEqual((empty['section_key'], empty['reasons']), ('notes', ['empty_section']))
        self.assertEqual([section['key'] for section in receipt['example']['sections']], ['body', 'notes'])
        sentence = runtime.finish()['output_object']['units'][1]['sentences'][0]
        self.assertEqual((sentence['text'], sentence['state'], sentence['normalized']), ('甲、乙', 'verified', True))
