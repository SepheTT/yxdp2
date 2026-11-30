"""Generic drug reference tools: served text is citable, gaps never are."""
from tests.support import test_env  # noqa: F401
import csv
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from contextlib import contextmanager

from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime import reference_data_tools as tools
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
from scripts.ddi.build_ddi_package import build as build_ddi
from scripts.labels.build_label_package import build as build_labels
from tests.unit import test_check_items_contract as items_fixture


def ddi_package(root):
    data = {'drugs': [dict(id=i, name=name, atc=[]) for i, name in enumerate(('x', 'y', 'z'), 1)],
            'interactions': [[1, 2, 'Major', 'm1']], 'mechanisms': {'m1': dict(text='合成说明')}}
    (root / 'ddi.json').write_text(json.dumps(data), encoding='utf-8')
    with (root / 'map.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['zh_name', 'ingredients_en', 'confirmed_by', 'note'])
        for name, ingredients in (('合成甲', ['x']), ('合成乙', ['y']), ('合成丙', ['z'])):
            writer.writerow([name, json.dumps(ingredients), '确认者', ''])
    build_ddi(root / 'ddi.json', root / 'map.csv', root / 'ddi')
    return root / 'ddi'


def label_package(root, *, dose_text='合成用法原文'):
    record = {'主表': {'来源网站': 'test', '记录ID': '1', '通用名称': '合成药片', '企业名称': '测试厂家',
                     '剂型': '片剂', '适应症': '合成适应症原文', '用法用量': dose_text},
              '规格列表': [{'序号': 1, '规格': '10mg'}],
              '批准文号列表': [{'序号': 1, '批准文号': 'H00000001', '原文': '国药准字 H00000001'}],
              '分类路径': [{'成分ID': 'i1', '成分名称': '合成成分', '英文名称': 'Ingredient'}],
              '章节条目': [], '质检': {'结论': '通过'}}
    (root / 'labels.json').write_text(json.dumps({'meta': {'db': 'synthetic'}, '说明书': [record]}), encoding='utf-8')
    build_labels(root / 'labels.json', root / 'labels', package_version='label-test-v1')
    return root / 'labels'


def registry(windowed=True):
    value = HostReceiptRegistry(request_id='run', run_id='run', scope=SCOPE_SKILL_KB)
    value.windowed_delivery = windowed
    return value


class ToolResultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': str(ddi_package(self.root)),
                                      'LABEL_LIBRARY_PACKAGE': str(label_package(self.root)),
                                      'CHECK_RUNNER_LABEL_PACKAGE': ''})
        env.start()
        self.addCleanup(env.stop)
        self.registry = registry()

    def test_checked_pairs_are_citable_reference_windows(self):
        out = tools.interactions(dict(drugs=['合成甲', '合成乙', '合成丙']), self.registry)
        by_pair = {(p['a'], p['b']): p for p in out['results']}
        hit, listed = by_pair[('合成甲', '合成乙')], by_pair[('合成甲', '合成丙')]
        self.assertEqual(hit['status'], 'hit')
        self.assertIn('合成说明', hit['content'])
        self.assertEqual(listed['status'], 'not_listed')
        for pair in (hit, listed):
            window = self.registry.delivery_windows[pair['source_ref']]
            self.assertEqual((window['text'], window['source']['source_role'], window['source']['channel']),
                             (pair['content'], 'reference', 'check_drug_interactions'))

    def test_unmapped_name_and_missing_package_have_no_citation(self):
        out = tools.interactions(dict(drugs=['合成甲', '库里没有的名字']), self.registry)
        self.assertEqual(out['results'][0]['status'], 'unmapped')
        self.assertNotIn('source_ref', out['results'][0])
        with patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': str(self.root / 'missing')}):
            out = tools.interactions(dict(drugs=['合成甲', '合成乙']), self.registry)
        self.assertEqual((out['package'], out['reason_codes']), (None, ['ddi_package_unavailable']))
        self.assertEqual(out['results'][0]['status'], 'db_unavailable')
        self.assertNotIn('source_ref', out['results'][0])

    def test_label_sections_are_citable_and_unavailable_package_is_named(self):
        out = tools.label_sections(dict(name='合成药片', sections=['用法用量']), self.registry)
        [section] = out['results']
        self.assertEqual((section['section_name'], section['content']), ('用法用量', '合成用法原文'))
        window = self.registry.delivery_windows[section['source_ref']]
        self.assertEqual(window['source']['channel'], 'read_drug_label')
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': ''}):
            out = tools.label_sections(dict(name='合成药片'), self.registry)
        self.assertEqual((out['results'], out['reason_codes']), ([], ['label_package_unavailable']))

    def test_package_answers_another_spelling_of_the_heading(self):
        [section] = tools.label_sections(dict(name='合成药片', sections=['适应证']), self.registry)['results']
        self.assertEqual((section['section_name'], section['content']), ('适应证', '合成适应症原文'))

    def test_long_package_section_marks_unread_tail_without_fake_continuation(self):
        package=SimpleNamespace(version='synthetic-v1',find=lambda *a:dict(results=[dict(
            locator=dict(label_id='synthetic',level='name'),section='合成节',title='合成资料',text='字'*4000+'尾')],reason_codes=[]))
        with patch.object(tools,'label_package',return_value=(package,[])):
            value=tools.label_sections(dict(name='合成对象',sections=['合成节']),self.registry)
        section,=value['results']
        self.assertEqual((section['original_chars'],section['delivered_chars'],section['tail_readable']),(4001,4000,False))
        entry,=value['limit_hits']
        self.assertEqual((entry['code'],entry['effect'],entry['unfinished'][0]['remaining']),('read_window_cap','incomplete',1))
        self.assertFalse(entry['next_step']['available'])

    def test_citation_holds_only_while_the_same_version_is_installed(self):
        ref = tools.interactions(dict(drugs=['合成甲', '合成乙']), self.registry)['results'][0]['source_ref']
        label = tools.label_sections(dict(name='合成药片', sections=['适应症']), self.registry)['results'][0]['source_ref']
        receipts = [self.registry.get(ref), self.registry.get(label)]
        self.assertTrue(all(tools.receipt_current(r) for r in receipts))
        with patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': '', 'LABEL_LIBRARY_PACKAGE': ''}):
            self.assertFalse(any(tools.receipt_current(r) for r in receipts))

    def test_tool_set_registers_both_tools_with_a_receipt_registry(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        meta = {'runtime_adapter': 'deep_agent', 'execution_protocol': 'tool_runtime_v1',
                'tool_runtime_tools_json': normalize_tool_runtime_tools(sorted(tools.REFERENCE_DATA_TOOLS),
                    runtime_mode='deep_agent', execution_protocol='tool_runtime_v1')}
        dispatch = SandboxDispatchContext(session=object(), warnings=[], trace_steps=[], emit=lambda *a, **k: None,
                                          strategy={}, version_meta=meta)
        dispatch.host_conn = object()
        built = _build_tool_runtime_tool_set(run_ctx=RunToolContext(run_id='r1', user_id='u1', is_admin=False),
                                             dispatch_ctx=dispatch)
        self.assertTrue(tools.REFERENCE_DATA_TOOLS <= set(built.executors))
        self.assertIsNotNone(dispatch.knowledge_receipt_registry)
        payload = built.executors['check_drug_interactions'](dict(drugs=['合成甲', '合成乙'])).payload
        self.assertTrue(payload['results'][0]['source_ref'])


class LedgerCitationTests(unittest.TestCase):
    make = items_fixture.CheckItemsTests.make
    window = items_fixture.CheckItemsTests.window
    claim = items_fixture.CheckItemsTests.claim
    row = items_fixture.CheckItemsTests.row
    append = items_fixture.CheckItemsTests.append
    finish = items_fixture.CheckItemsTests.finish

    def setUp(self):
        items_fixture.CheckItemsTests.setUp(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': str(ddi_package(Path(temp.name)))})
        env.start()
        self.addCleanup(env.stop)
        self.authorize.side_effect = items_fixture.real_authorize_source
        self.unknown.return_value = (None, None)
        pair = tools.interactions(dict(drugs=['合成甲', '合成乙']), self.registry)['results'][0]
        self.registry.return_window(pair['source_ref'])
        self.registry.send_window(pair['source_ref'], 0, pair['content'])
        self.pair_ref = pair['source_ref']

    def report_item(self):
        self.append([self.row(basis=[self.claim(self.object_ref), self.claim(self.pair_ref)])])
        return self.finish()['output_object']['items'][0]

    def test_interaction_receipt_is_a_verified_reference_original(self):
        item = self.report_item()
        self.assertEqual(item['conclusion_code'], 'issue')
        self.assertEqual(item['basis_status']['reference_original'], 'verified')

    def test_replaced_package_downgrades_only_that_item(self):
        with patch('app.services.tool_runtime.reference_data_tools.receipt_current', return_value=False):
            item = self.report_item()
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertIn('reference_original_basis_missing', item['gap_reasons'])


class RecordReportChannelTests(unittest.TestCase):
    def test_confirmed_label_and_reference_tools_are_citable_in_record_reports(self):
        from app.services.patient_record_result_contract import _basis_ref
        for windowed in (True, False):
            for channel in ('confirmed_label', 'check_drug_interactions', 'read_drug_label', 'search_skill_kb'):
                with self.subTest(windowed=windowed, channel=channel):
                    value = registry(windowed)
                    receipt = value.mint(document_id='d', document_name='合成说明书', usage='citation',
                        runtime_owner='tool_runtime', chunk_id='c', excerpt='合成原文', origin_run_id='run',
                        channel=channel, delivery_window=(0, 4) if windowed else None)
                    if windowed:
                        value.return_window(receipt.source_ref)
                        value.send_window(receipt.source_ref, 0, '合成原文')
                    ref, reason = _basis_ref(value, 'run', dict(source_ref=receipt.source_ref))
                    self.assertIsNone(reason)
                    self.assertEqual(ref['source_ref'], receipt.source_ref)

    def test_other_channels_stay_rejected(self):
        from app.services.patient_record_result_contract import _basis_ref
        value = registry(False)
        receipt = value.mint(document_id='d', document_name='合成文档', usage='citation', runtime_owner='tool_runtime',
            chunk_id='c', excerpt='合成原文', origin_run_id='run', channel='read_uploaded_file')
        self.assertEqual(_basis_ref(value, 'run', dict(source_ref=receipt.source_ref))[1], 'basis_not_returned_this_run')


if __name__ == '__main__':
    unittest.main()


class RecordReferenceFallbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(label_package(Path(temp.name))),
                                      'CHECK_RUNNER_LABEL_PACKAGE': ''})
        env.start()
        self.addCleanup(env.stop)

    def read(self, hospital):
        from contextlib import nullcontext
        from app.services.material_blocks.skill_input import RecordSkillInput
        reader = SimpleNamespace(delivery=SimpleNamespace(expected={'m1': dict(name='合成药片', route='口服')}),
            conn=object(), registry=registry(), run_id='run', context=dict(user_id='actor'),
            loop_budget=SimpleNamespace(admit=lambda *_: None, payload=lambda *_: None), cancelled=lambda: False)
        with patch('app.services.material_blocks.skill_input.material_connection_scope', return_value=nullcontext()), \
             patch('app.services.material_blocks.label_sections.LabelReader', return_value=lambda *a, **k: hospital):
            return RecordSkillInput.reference(reader, dict(entry_id='m1', sections=['适应症']))

    def test_package_answers_when_no_hospital_label_is_confirmed(self):
        out = self.read(dict(results=[], reason_codes=['label_medication_not_frozen'], selection={}))
        [section] = out['results']
        self.assertEqual((section['provider'], section['content']), ('package', '合成适应症原文'))
        self.assertIn('label_medication_not_frozen', out['reason_codes'])

    def test_confirmed_hospital_label_wins(self):
        hospital = dict(results=[dict(section_name='适应症', content='本院原文', source_ref='s1')], reason_codes=[], selection={})
        self.assertEqual(self.read(hospital)['results'], hospital['results'])

    def test_unresolved_hospital_product_does_not_return_package(self):
        result = self.read(dict(results=[], selection={'candidates': [{}, {}]},
                                reason_codes=['needs_product_confirmation']))
        self.assertEqual(result['results'], [])
        self.assertIn('确认产品', result['notice'])

    def test_selected_hospital_missing_section_keeps_reason_when_package_unavailable(self):
        hospital = dict(results=[], matched_doc_ids=['d'], reason_codes=[],
            ocr_excluded_sections={'适应症': [2]}, selection={'candidates': [
                dict(doc_id='d', product=dict(generic_name='合成药片', approval_number='国药准字H00000001'))]})
        with patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
            out = self.read(hospital)
        self.assertEqual(set(out['reason_codes']), {'label_section_missing:适应症', 'label_package_unavailable'})
        self.assertEqual(out['results'], [])

    def test_record_partial_hospital_read_fills_only_missing_section(self):
        hospital = dict(results=[dict(section_name='适应症', content='本院部分', section_complete=False)],
            matched_doc_ids=['d'], reason_codes=[], ocr_excluded_sections={'适应症': [2]},
            selection={'candidates': [
                dict(doc_id='d', product=dict(generic_name='合成药片', approval_number='国药准字H00000001'))]})
        out = self.read(hospital)
        self.assertEqual(out['results'][0]['content'], '本院部分')
        self.assertEqual(out['results'][1]['provider'], 'package')
        self.assertIn('说明书数据包', out['ocr_notices'][0])
        self.assertIn('label_section_missing:适应症', out['reason_codes'])


class ConfirmedLabelToolTests(unittest.TestCase):
    setUp = ToolResultTests.setUp

    def test_hospital_variant_is_classification_only_and_follows_exact_package(self):
        from app.services import label_library
        from tests.unit.test_label_catalog import document

        data = json.loads((self.root / 'labels.json').read_text())
        record = data['说明书'][0]
        records = []
        for number, name in enumerate(('合成甲注射液', '０．９％合成乙注射液'), 1):
            meta = dict(record['主表'], 通用名称=name, 记录ID=str(number), 剂型='注射液')
            records.append(dict(record, 主表=meta))
        source = self.root / 'variants.json'
        source.write_text(json.dumps(dict(data, 说明书=records)))
        output = self.root / 'variants'
        build_labels(source, output, package_version='variant-test-v1')
        package = label_library.load(output)
        self.addCleanup(package.close)

        def doc(name):
            return document(name=name, text='【成份】本院合成成份。\n【用法用量】本院合成用法。')

        sections = ['成份', '用法用量']
        product = dict(name='０．９％合成甲注射液', route='静滴')
        with self.hospital([doc('合成甲注射液')], product) as reader, \
                patch.object(tools, 'label_package', return_value=(package, [])):
            found = reader.read_product(product, sections, allow_variants=True)
            self.assertEqual(found['matched_doc_ids'], ['d'])
            self.assertEqual([(h['section_name'], h['variant_level']) for h in found['results']],
                             [('成份', 'name_variant')])
            self.assertEqual(self.read(reader, dict(product, sections=['用法用量']))['results'], [])
        product = dict(name='0.9%合成乙注射液', route='静滴')
        with self.hospital([doc('合成乙注射液')], product) as reader, \
                patch.object(tools, 'label_package', return_value=(package, [])):
            found = reader.read_product(product, sections, allow_variants=True)
            self.assertFalse(found['results'])
            self.assertNotIn('variant_level', found['selection'])
            exact = self.read(reader, dict(product, sections=['用法用量']))
            self.assertEqual(exact['results'][0]['match_level'], label_library.LEVEL_LABEL['name'])
        with self.hospital([doc(product['name'])], product) as reader, \
                patch.object(tools, 'label_package', side_effect=AssertionError('use exact hospital card')):
            found = reader.read_product(product, sections, allow_variants=True)
            self.assertEqual(found['matched_doc_ids'], ['d'])
            self.assertNotIn('variant_level', found['selection'])

    def test_selected_hospital_section_missing_does_not_query_package(self):
        from tests.unit.test_label_catalog import document
        args = dict(name='合成药片', sections=['适应症'])
        with self.hospital([document(name='合成药片')], args) as reader, \
                patch.object(tools, 'label_package') as load:
            out = self.read(reader, args)
        load.assert_not_called()
        self.assertIn('label_section_missing:适应症', out['reason_codes'])
        self.assertFalse(out['results'])

    def test_hospital_variant_requires_a_positively_compatible_route(self):
        from tests.unit.test_label_catalog import document

        confirmed = document(name='合成甲注射液', text='【成份】本院原文。')
        for route in (None, '口服', '外用', '涂患处', '未知途径'):
            product = dict(name='5%合成甲注射液', route=route)
            with self.subTest(route=route), self.hospital([confirmed], product) as reader, \
                    patch.object(tools, 'label_package', return_value=(None, [])) as load:
                result = reader.read_product(product, ['成份'], allow_variants=True)
                self.assertEqual(result['reason_codes'], ['no_drug_label'])
                self.assertFalse(result['results'])
                load.assert_not_called()

    def test_hospital_draft_blocks_package_variant_by_base_name(self):
        from app.services.label_package_fallback import package_query
        from app.services.material_blocks import label_catalog as cards
        from app.services.packet_classification_sources import can_try_package
        from tests.unit.test_label_catalog import document

        for card_name, query_names in (
                ('合成甲注射液', ('合成甲注射液', '5%合成甲注射液')),
                ('合成甲', ('合成甲', '5%合成甲', '5%合成甲注射液')),
                ('合成甲片', ('5%合成甲注射液',)),
                ('10%合成甲', ('5%合成甲',))):
            card = dict(product=dict(generic_name=card_name))
            draft = dict(doc_id='draft', reason='label_unconfirmed', card=card)
            for query_name in query_names:
                for docs, incomplete, expected in (([draft], [], 'label_unconfirmed'),
                                                   ([], [card], 'label_catalog_identity_incomplete')):
                    with self.subTest(card=card_name, query=query_name, expected=expected):
                        product = dict(name=query_name, route='静滴', specification='10ml:0.5g')
                        scope = dict(documents=docs, preferences={}, hospital_id=None,
                                     incomplete_identities=incomplete, transition={}, preferences_revision=0)
                        with self.hospital([], product) as reader, patch.object(cards, 'load_tool_scope', return_value=scope), \
                                patch.object(tools, 'label_package', return_value=(None, [])):
                            result = reader.read_product(product, ['成份'], allow_variants=True)
                        self.assertEqual(result['reason_codes'], [expected])
                        self.assertFalse(result['results'])
                        self.assertIsNone(package_query(result, product, ['成份'],
                            allow_unmatched=can_try_package(result['reason_codes'])))

        product = dict(name='5%合成甲注射液', route='静滴', specification='10ml:0.5g')
        confirmed = document(name='合成甲注射液', specs=['10ml:0.5g'], text='【成份】本院原文。')
        sparse = dict(product=dict(generic_name='合成甲'))
        pending = dict(doc_id='draft', reason='label_unconfirmed', card=sparse)
        scope = dict(documents=[confirmed[0], pending], preferences={}, hospital_id=None,
                     incomplete_identities=[sparse], transition={}, preferences_revision=0)
        with self.hospital([confirmed], product) as reader, patch.object(cards, 'load_tool_scope', return_value=scope), \
                patch.object(tools, 'label_package', return_value=(None, [])):
            result = reader.read_product(product, ['成份'], allow_variants=True)
        self.assertEqual(result['matched_doc_ids'], ['d'])
        self.assertEqual(result['selection']['variant_level'], 'name_variant')

    def test_equivalent_approval_numbers_and_ambiguous_confirmed_products(self):
        from tests.unit.test_label_catalog import document
        doc = document(name='合成药片', text='【适应症】合成本院原文。')
        doc[0]['card']['product']['approval_number'] = '国药准字H20000079'
        from app.services.document_identity_extractor import digest
        doc[0]['card_hash'] = digest(doc[0]['card'])
        for approval in ('国药准字H20000079', 'H20000079'):
            args = dict(name='合成药片', approval_number=approval, sections=['适应症'])
            with self.subTest(approval=approval), self.hospital([doc], args) as reader:
                [hit] = self.read(reader, args)['results']
                self.assertEqual(hit['provider'], 'hospital')
        args = dict(name='合成药片', approval_number='进口药品注册证号H20000079', sections=['适应症'])
        with self.hospital([doc], args) as reader:
            result = self.read(reader, args)
        self.assertEqual(result['results'][0]['provider'], 'package')
        self.assertIn('no_exact_product_label', result['reason_codes'])
        args = dict(name='合成药片', sections=['适应症'])
        with self.hospital([doc, document('other', name='合成药片', manufacturer='乙厂')], args) as reader:
            result = self.read(reader, args)
        self.assertEqual(len(result['selection']['candidates']), 2)
        self.assertEqual(result['results'], [])
        self.assertIn('确认产品', result['notice'])
    @contextmanager
    def hospital(self, docs, args):
        from tests.unit.test_label_catalog import reader_fixture
        from app.services.material_blocks import label_catalog as cards
        product = dict(name=args['name'], route=args.get('route'), specification=args.get('spec'),
            approval_number=args.get('approval_number'))
        with reader_fixture(docs, product) as reader:
            scope = dict(reader.scope, documents=[d[0] for d in docs], preferences={}, hospital_id=None,
                catalog_complete=True)
            with patch.object(cards, 'load_tool_scope', return_value=scope), \
                    patch('app.services.material_blocks.label_sections.LabelReader', return_value=reader):
                yield reader

    def read(self, reader, args):
        return tools.label_sections(args, reader.registry, conn=reader.conn, run_id='run', actor='actor')

    def test_generic_tool_selects_normalized_compound_strength(self):
        from tests.unit.test_label_catalog import document
        args = dict(name='某药口服溶液', spec='25mg', sections=['用法用量'])
        docs = [document(specs=['5ml：25mg'], text='【用法用量】匹配原文。'),
                document('other', specs=['5ml：50mg'])]
        with self.hospital(docs, args) as reader, patch.object(
                tools, 'label_package', side_effect=AssertionError('hospital section needs no package')):
            out = self.read(reader, args)
            [hit] = out['results']
            self.assertEqual((hit['content'], hit['provider']), ('【用法用量】匹配原文。', 'hospital'))
            self.assertEqual(reader.registry.get(hit['source_ref']).document_id, 'd')

    def test_confirmed_original_receipt_and_source_without_package(self):
        from tests.unit.test_label_catalog import document
        args = dict(name='某药口服溶液', route='口服', spec='5mg', approval_number='国药准字H20250001', sections=['用法用量'])
        with self.hospital([document(text='【用法用量】本院原文。')], args) as reader, \
                patch.object(tools, 'label_package', side_effect=AssertionError('hospital section needs no package')):
            [hit] = self.read(reader, args)['results']
            self.assertEqual((hit['content'], hit['provider'], hit['source']), ('【用法用量】本院原文。', 'hospital', '本院说明书'))
            receipt = reader.registry.get(hit['source_ref'])
            self.assertEqual((receipt.document_id, receipt.channel), ('d', 'confirmed_label'))
            self.assertIsNotNone(receipt.exact_evidence_scope)

    def test_unconfirmed_superseded_and_revoked_acl_never_read(self):
        from tests.unit.test_label_catalog import document
        from app.services import document_retrieval_gateway as gateway
        from app.services.material_blocks import label_catalog as cards
        args = dict(name='某药口服溶液', sections=['用法用量'])
        for reason in ('label_unconfirmed', 'label_superseded', 'label_not_current', 'source_default_excluded', 'label_access_denied'):
            docs = [document(reason=None if reason == 'label_access_denied' else reason)]
            with self.subTest(reason=reason), self.hospital(docs, args) as reader, \
                    patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])), \
                    patch.object(gateway, 'fetch_evidence') as fetch:
                if reason == 'label_access_denied':
                    with patch.object(cards, 'inventory', return_value=[]):
                        out = self.read(reader, args)
                else:
                    out = self.read(reader, args)
                self.assertEqual(out['results'], [])
                self.assertIn(reason, out['reason_codes'])
                fetch.assert_not_called()

    def test_hospital_without_exclusion_keeps_original_and_reports_missing_heading(self):
        from tests.unit.test_label_catalog import document
        args = dict(name='合成药片', spec='10mg', sections=['用法用量', '适应症'])
        with self.hospital([document(name='合成药片', specs=['10mg'], text='【用法用量】本院用法。')], args) as reader:
            out = self.read(reader, args)
        by_section = {h['section_name']: h for h in out['results']}
        self.assertEqual((by_section['用法用量']['content'], by_section['用法用量']['source']), ('【用法用量】本院用法。', '本院说明书'))
        self.assertNotIn('适应症', by_section)
        self.assertIn('label_section_missing:适应症', out['reason_codes'])

    def test_pdf_exclusion_uses_pinned_approval_and_keeps_receipts_separate(self):
        import fitz
        from tests.unit.test_document_ocr_partial_evidence import build, chapter_ir, receipt
        from tests.unit.test_label_catalog import document
        from app.services import document_identity_extractor as identity
        from app.services import document_retrieval_gateway as gateway
        from app.services.document_version_scope_service import CanonicalDocumentScope

        for body, approval, excluded, last_heading in (
                ('本院可核部分。', '国药准字H00000001', True, '禁忌'),
                ('', '国药准字H00000001', True, '禁忌'),
                ('本院可核部分。', '国药准字H00000002', True, '禁忌'),
                ('本院可核部分。', None, True, '禁忌'),
                ('本院可核部分。', '国药准字H00000001', True, '适应症'),
                ('本院完整正文。', '国药准字H00000001', False, '禁忌'),
                (None, '国药准字H00000001', True, '用法用量')):
            with self.subTest(body=body, approval=approval, excluded=excluded, last=last_heading), fitz.open() as pdf:
                first_page = '【用法用量】本院用法。\n【适应症】' + body if body is not None else '无可核标题。'
                for page_text in (first_page, '第二页合成内容。', f'【{last_heading}】第三页可核原文。'):
                    pdf.new_page().insert_text((30, 50), page_text, fontname='china-s')
                with fitz.open(stream=pdf.tobytes(), filetype='pdf') as reopened:
                    ir = chapter_ir(*(page.get_text().strip() for page in reopened))
                projection = build(ir, [2] if excluded else [])
                doc, live, _ = document(key='doc-equipment', name='合成药片')
                live.update(active_parse_run_id=ir['parse_run_id'], active_retrieval_projection_id=projection['projection_id'],
                            active_projection_hash=projection['projection_hash'], _active_ocr_quality=receipt() if excluded else None)
                chunks = [{**c, 'text': c['evidence_text'], 'kb_chunk_id': c['chunk_id']} for c in projection['chunks']]
                card = doc['card']
                card['product']['approval_number'] = approval
                card['source_snapshot'] = identity.snapshot(live)
                card['sections'] = identity._locate_sections(live, chunks)
                doc.update(card_hash=identity.digest(card), source_snapshot=card['source_snapshot'])
                exact = CanonicalDocumentScope(doc['doc_id'], ir['parse_run_id'], projection['projection_id'])
                scope = SimpleNamespace(canonical_scopes=[exact], authoritative_doc_title=lambda _: '合成说明书.pdf')
                args = dict(name='合成药片', sections=['适应症', '用法用量', '药物相互作用'])
                with self.hospital([(doc, live, None)], args) as reader, \
                        patch.object(identity, 'load_identity_windows', return_value=chunks), \
                        patch.object(gateway, 'resolve_retrieval_scope', return_value=scope), \
                        patch.object(gateway, 'fetch_evidence', side_effect=lambda conn, exact_chunk_ids, **kwargs:
                            [c for c in chunks if c['chunk_id'] in exact_chunk_ids]):
                    out = self.read(reader, args)
                originals = [h for h in out['results'] if h['provider'] == 'hospital']
                supplements = [h for h in out['results'] if h['provider'] == 'package']
                self.assertTrue(any(h['section_name'] == '用法用量' for h in originals))
                self.assertTrue(all(reader.registry.get(h['source_ref']).channel == 'confirmed_label' for h in originals))
                self.assertEqual(excluded, bool(out.get('ocr_notices')))
                if excluded:
                    self.assertNotIn('第二页合成内容', ''.join(h['content'] for h in originals))
                    self.assertIn('第 2 页', out['ocr_notices'][0])
                if excluded and body == '':
                    self.assertNotIn('适应症', [h['section_name'] for h in originals])
                if last_heading == '适应症':
                    self.assertEqual({h['page_no'] for h in originals if h['section_name'] == '适应症'}, {1, 3})
                if body is None:
                    self.assertIn('章节尚未核实', out['ocr_notices'][0])
                    self.assertNotIn('适应症', out['ocr_notices'][0])
                if excluded and body is not None and approval == '国药准字H00000001':
                    [hit] = supplements
                    self.assertEqual((hit['section_name'], hit['content'], hit['source'], hit['match_level']),
                                     ('适应症', '合成适应症原文', '说明书数据包', '批准文号一致'))
                    package_ref = reader.registry.get(hit['source_ref'])
                    self.assertEqual(package_ref.channel, 'read_drug_label')
                    self.assertTrue(package_ref.document_name.startswith('说明书数据包'))
                    self.assertTrue(tools.receipt_current(package_ref))
                    self.assertIn('补充文字来自说明书数据包', out['ocr_notices'][0])
                else:
                    self.assertEqual(supplements, [])

    def test_hospital_heading_spelled_differently_is_the_same_section(self):
        from tests.unit.test_label_catalog import document
        args = dict(name='合成药片', spec='10mg', sections=['成分'])
        with self.hospital([document(name='合成药片', specs=['10mg'], text='【成份】本院成份原文。')], args) as reader, \
                patch.object(tools, 'label_package') as package:
            out = self.read(reader, args)
        [section] = out['results']
        self.assertEqual((section['section_name'], section['source']), ('成份', '本院说明书'))
        self.assertNotIn('label_section_missing:成分', out['reason_codes'])
        package.assert_not_called()

    def test_explicit_product_constraints_do_not_read_another_product(self):
        from tests.unit.test_label_catalog import document
        for extra in (dict(route='静脉注射'), dict(spec='20mg'), dict(approval_number='wrong')):
            args = dict(name='某药口服溶液', sections=['用法用量'], **extra)
            with self.subTest(extra=extra), self.hospital([document()], args) as reader, \
                    patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
                out = self.read(reader, args)
                self.assertEqual(out['results'], [])
                self.assertIn('no_exact_product_label', out['reason_codes'])
