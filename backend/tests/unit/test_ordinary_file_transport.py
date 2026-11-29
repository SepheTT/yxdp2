from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.services import general_run_knowledge_source_service as saved_sources
from app.services import ordinary_file_material as materials
from app.services.chat_artifact_service import validate_knowledge_grounding
from app.services.common_result_exit_service import verify_submission
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_runtime.ordinary_file_delivery import NAME, OrdinaryFileDelivery
from app.services.tool_runtime.ordinary_file_submission import coverage, submit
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
        packet = reader.read({})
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
        self.assertEqual([row['state'] for row in rows], ['verified', 'manual_required', 'blocked'])
        self.assertEqual(rows[0]['cells'], {'item': '取原文', 'position': '1'})
        self.assertEqual(rows[1]['reasons'], ['quote_not_unique_in_source'])
