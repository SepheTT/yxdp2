"""Hospital-first delivery and ranked lookup using only synthetic packages."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.services import label_library
from app.services.check_runner import basis, labels, tools
from app.services.check_runner.contract import validate_tool_bindings
from app.services.check_runner.model import CheckItem, Group, Unit
from app.services.material_blocks import label_catalog, label_sections
from scripts.labels.build_label_package import build


def record(key='1', name='甲药片', *, spec='10mg', ingredient='甲药',
           revised='2026-01-01', approved='2025-01-01', sections=None, items=None,
           approval='H00000001'):
    return {
        '主表': {'来源网站': 'site_a', '记录ID': key, '通用名称': name,
               '企业名称': '某甲公司', '剂型': label_catalog.name_form(name)[1],
               '核准日期': approved, '说明书修订日期': revised,
               **({'用法用量': '整节说明一', '禁忌': '整节说明二'} if sections is None else sections)},
        '规格列表': [{'序号': 1, '规格': spec}] if spec else [],
        '批准文号列表': [{'序号': 1, '规格': spec, '文号类型': '国药准字',
                      '批准文号': approval, '原文': '国药准字' + approval}] if approval else [],
        '分类路径': [{'成分ID': ingredient, '成分名称': ingredient}] if ingredient else [],
        '章节条目': items or [], '质检': {'结论': '通过'},
    }


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.count = 0

    def package(self, *records):
        self.count += 1
        source = self.root / f'source{self.count}.json'
        source.write_text(json.dumps({'说明书': list(records)}, ensure_ascii=False), encoding='utf-8')
        out = self.root / f'package{self.count}'
        build(source, out, package_version='test-v1')
        package = label_library.load(out)
        self.addCleanup(package.close)
        return package

    def find(self, package, **row):
        return package.find(row, ['用法用量'])

    def test_approval_level_and_delivered_identity(self):
        package = self.package(record())
        answer = self.find(package, name='甲药片', approval_number='国药准字 h 00000001')
        self.assertEqual(answer['selection'], dict(level='approval', candidates=1,
            label_id='site_a:1', package_version='test-v1', missing_sections=[]))
        result = answer['results'][0]
        self.assertEqual(result['title'], '甲药片（某甲公司，国药准字H00000001）〔批准文号一致〕')
        self.assertEqual(result['source_ref'], 'label:test-v1:site_a:1#用法用量')
        self.assertEqual((result['section'], result['page_no'], result['text']), ('用法用量', None, '整节说明一'))
        self.assertEqual(result['locator'], dict(provider='package', level='approval', label_id='site_a:1',
            candidates=1, package_version='test-v1', source=package.source_label))

    def test_name_spec_level_and_spec_normalization(self):
        for requested, stored in [('10 mg（以名称计）', '10mg*7片'), ('1 克', '1g×2'),
                                  ('2毫升', '2ml'), ('3微克', '3ug'), ('3ug', '3μg')]:
            with self.subTest(requested=requested):
                package = self.package(record(spec=stored))
                self.assertEqual(self.find(package, name='甲药片', specification=requested)['selection']['level'], 'name_spec')

    def test_shared_strength_rules_and_literal_package_storage(self):
        from tests.unit.test_label_specification import EQUIVALENT, DIFFERENT
        for expected, cases in (('name_spec', EQUIVALENT), ('name', DIFFERENT)):
            for requested, stored in cases:
                with self.subTest(requested=requested, stored=stored):
                    specs = stored if isinstance(stored, list) else [stored]
                    value = record(approval=None)
                    value['规格列表'] = [{'序号': i, '规格': spec} for i, spec in enumerate(specs)]
                    package = self.package(value)
                    answer = self.find(package, name='甲药片', specification=requested)
                    self.assertEqual(answer['selection']['level'], expected)
                    self.assertEqual([r[0] for r in package.conn.execute(
                        'SELECT specification FROM specs ORDER BY ordinal')], specs)

    def test_name_level_when_spec_missing_or_different(self):
        package = self.package(record(approval=None))
        for spec in (None, '20mg'):
            answer = self.find(package, name='甲药片', specification=spec)
            self.assertEqual(answer['selection']['level'], 'name')
            self.assertIn('无文号）〔通用名一致，规格未对上或未提供〕', answer['results'][0]['title'])

    def test_ingredient_longest_prefix_and_minimum_length(self):
        package = self.package(record('1'), record('2', name='乙药片', ingredient='甲药乙'),
                               record('3', name='丙药片', ingredient='甲'))
        answer = self.find(package, name='甲药乙复合片')
        self.assertEqual((answer['selection']['level'], answer['selection']['label_id'],
                          answer['selection']['candidates']), ('ingredient', 'site_a:2', 1))
        self.assertIn('〔仅成分一致，非同一产品，仅供参考〕', answer['results'][0]['title'])
        self.assertEqual(self.find(package, name='甲丙片')['reason_codes'], ['no_drug_label'])

    def test_approval_cannot_override_contradictory_name(self):
        answer = self.find(self.package(record()), name='乙药片', approval_number='H00000001')
        self.assertEqual(answer['results'], [])
        self.assertEqual(answer['reason_codes'], ['no_drug_label'])

    def test_first_matching_level_stops_before_richer_lower_level(self):
        package = self.package(record('1', sections={}), record('2', approval='H00000002'))
        answer = self.find(package, name='甲药片', approval_number='H00000001', specification='10mg')
        self.assertEqual(answer['selection']['level'], 'approval')
        self.assertEqual(answer['results'], [])
        self.assertEqual(answer['reason_codes'], ['section_heading_missing'])

    def test_name_normalization_and_exact_form(self):
        package = self.package(record('1', name='甲药片'), record('2', name='甲药注射液'))
        answer = self.find(package, name=' 甲 药片（国采） ')
        self.assertEqual((answer['selection']['level'], answer['selection']['candidates']), ('name', 1))
        self.assertEqual(answer['selection']['label_id'], 'site_a:1')

    def test_route_filters_bare_names_at_every_level(self):
        package = self.package(record('1'), record('2', name='甲药注射液'))
        for route, selected in [('po', 'site_a:1'), ('口服', 'site_a:1'),
                                ('iv', 'site_a:2'), ('肌内注射', 'site_a:2'), ('sc', 'site_a:2')]:
            for fields in ({}, {'approval_number': 'H00000001'}, {'specification': '10mg'}):
                with self.subTest(route=route, fields=fields):
                    self.assertEqual(self.find(package, name='甲药', route=route, **fields)['selection']['label_id'], selected)
        self.assertEqual(self.find(package, name='甲药', route='未知')['results'], [])
        answer = self.find(package, name='甲药复合', route='口服')
        self.assertEqual((answer['selection']['level'], answer['selection']['label_id']), ('ingredient', 'site_a:1'))

    def test_deterministic_selection_prefers_sections_then_date_then_id(self):
        package = self.package(record('4', revised='2028-01-01', sections={'禁忌': '说明'}),
                               record('3', revised='2025-01-01'), record('2'), record('1'))
        answer = self.find(package, name='甲药片')
        self.assertEqual((answer['selection']['label_id'], answer['selection']['candidates']), ('site_a:1', 4))
        self.assertEqual(self.find(package, name='甲药片'), answer)
        package = self.package(record('1', revised=None, approved='2027-01-01'), record('2'))
        self.assertEqual(self.find(package, name='甲药片')['selection']['label_id'], 'site_a:1')

    def test_ingredient_prefix_ranking_uses_only_route_compatible_products(self):
        package = self.package(record('1'), record('2', name='乙药注射液', ingredient='甲药乙'))
        answer = self.find(package, name='甲药乙复合', route='口服')
        self.assertEqual((answer['selection']['level'], answer['selection']['label_id']), ('ingredient', 'site_a:1'))

    def test_ingredient_level_keeps_route_implied_by_requested_form(self):
        package = self.package(record('1', name='甲药注射液'), record('2', name='甲药胶囊'))
        answer = self.find(package, name='甲药复合片')
        self.assertEqual((answer['selection']['level'], answer['selection']['label_id']), ('ingredient', 'site_a:2'))
        package = self.package(record('1', name='甲药注射液'))
        self.assertEqual(self.find(package, name='甲药复合片')['reason_codes'], ['no_drug_label'])

    def test_table_shapes_never_degrade_into_characters(self):
        for table, rows in [([['a', 'b'], ['1', None]], ['a | b', '1 | ']),
                            ([{'列一': 'a', '列二': 'b'}, {'列一': '1'}], ['列一 | 列二', 'a | b', '1 | ']),
                            ({'headers': ['a', 'b'], 'rows': [['1', '2']]}, ['a | b', '1 | 2']),
                            ({'其他': 1}, ['{"其他": 1}'])]:
            with self.subTest(table=table):
                text = label_library.format_section([dict(content='条目', table_json=table)])
                self.assertEqual(text, '1. ' + '\n'.join(['条目', *rows]))

    def test_more_requested_sections_wins_before_date(self):
        package = self.package(record('1', revised='2028-01-01', sections={'用法用量': '说明'}), record('2'))
        answer = package.find(dict(name='甲药片'), ['用法用量', '禁忌', '注意事项'])
        self.assertEqual(answer['selection']['label_id'], 'site_a:2')
        self.assertEqual(answer['selection']['missing_sections'], ['注意事项'])
        self.assertEqual(answer['reason_codes'], ['section_heading_missing'])

    def test_numbered_items_tables_and_full_section(self):
        package = self.package(record(items=[
            {'字段名': '用法用量', '条目序号': 4, '内容': '条目二', '表格JSON': [['a', 'b', 'c'], ['1', '2', '3']]},
            {'字段名': '用法用量', '条目序号': 0, '内容': '条目一'}]))
        answer = package.find(dict(name='甲药片'), ['用法用量', '禁忌'])
        self.assertEqual([r['text'] for r in answer['results']], ['1. 条目一\n2. 条目二\na | b | c\n1 | 2 | 3', '整节说明二'])

    def test_missing_sections_and_empty_items_are_not_delivered(self):
        package = self.package(record(sections={}, items=[
            {'字段名': '用法用量', '条目序号': 0, '内容': '  '}]))
        answer = package.find(dict(name='甲药片'), ['用法用量', '禁忌', '禁忌'])
        self.assertEqual(answer['results'], [])
        self.assertEqual(answer['selection']['missing_sections'], ['用法用量', '禁忌'])
        self.assertEqual(answer['reason_codes'], ['section_heading_missing'])

    def test_no_name_cannot_match_by_approval_alone(self):
        answer = self.find(self.package(record()), approval_number='H00000001')
        self.assertEqual(answer['results'], [])
        self.assertEqual(answer['reason_codes'], ['no_drug_label'])

    def test_row_adapter_uses_standard_keys(self):
        inputs = dict(name='甲药片', route='po', spec='10mg', approval_number='H00000001')
        self.assertEqual(labels.row(inputs), dict(name='甲药片', route='po', specification='10mg', approval_number='H00000001'))
        self.assertEqual(labels.row({}), dict(name=None, route=None, specification=None, approval_number=None))

    def test_hospital_result_prevents_package_query_and_keeps_receipt(self):
        hospital = Mock(return_value=dict(results=[dict(doc_title='资料一', section_name='用法用量',
            page_no=2, content='本院原文', source_ref='receipt1', doc_id='doc1')], reason_codes=[]))
        package = Mock()
        answer = labels.provider(hospital=hospital, package=package)({'name': '甲药片'}, {'sections': ['用法用量']})
        package.find.assert_not_called()
        hospital.assert_called_once_with(labels.row({'name': '甲药片'}), ['用法用量'])
        self.assertEqual(answer, dict(results=[dict(title='资料一〔本院已确认说明书〕', section='用法用量',
            page_no=2, text='本院原文', source_ref='receipt1', locator=dict(provider='hospital', level='hospital', doc_id='doc1'))], reason_codes=[]))

    def test_selected_product_ocr_supplement_requires_same_approval(self):
        package = self.package(record())
        original = dict(doc_title='本院原件', section_name='用法用量', page_no=1, content='本院原文',
                        source_ref='original', doc_id='d')
        for case, approval, local_sections, damaged in (
                ('完整本院', 'H00000001', [dict(original, section_complete=True)], False),
                ('普通缺章', 'H00000001', [], False),
                ('受损同号', '国药准字H00000001', [], True),
                ('受损异号', 'H00000099',
                 [dict(original, section_complete=False, excluded_page_numbers=[2])], True)):
            selection = dict(selection_reason='unique_exact_product',
                candidates=[dict(doc_id='d', product=dict(generic_name='甲药片', approval_number=approval))])
            local = dict(results=local_sections, reason_codes=[], matched_doc_ids=['d'], selection=selection,
                         ocr_excluded_sections={'用法用量': [2]} if damaged else {})
            with self.subTest(case=case):
                result = labels.provider(hospital=Mock(return_value=local), package=package)(
                    {'name': '甲药片'}, {'sections': ['用法用量']})
                self.assertEqual([hit['locator']['level'] for hit in result['results']],
                                 ['hospital'] * len(local_sections) + (['approval'] if case == '受损同号' else []))
                self.assertEqual(bool(result.get('ocr_notices')), damaged)
                if case == '受损异号':
                    hit, = result['results']
                    self.assertFalse(hit['section_complete'])
                    self.assertEqual(hit['locator']['excluded_page_numbers'], [2])
                    notice = result['ocr_notices'][0]
                    warnings = []
                    delivered, gaps = basis.collect(targets=[('c1', 'u1')],
                        units=[Unit('u1', 'g1', '条目', {'药名': '甲药片'}, {})],
                        groups=[Group('g1', '组', ('u1',))],
                        check_items=[CheckItem('c1', '检查', '核对', 's1', ('drug_label',))],
                        tool_bindings={'drug_label': {'name': '药名'}}, tool_options={},
                        providers={'drug_label': lambda *_: result}, kb_search=lambda *_: [], warnings=warnings)
                    self.assertEqual((gaps['source_notices'], warnings), ({'u1': [notice]}, [notice]))
                    self.assertEqual(delivered[0].locator['excluded_page_numbers'], [2])

    def test_hospital_failure_falls_back_and_preserves_reasons(self):
        package = self.package(record())
        hospital = Mock(return_value=dict(results=[], reason_codes=['label_catalog_scope_unavailable']))
        answer = labels.provider(hospital=hospital, package=package)({'name': '甲药片'}, {'sections': ['用法用量']})
        self.assertEqual(answer['reason_codes'], [])
        self.assertEqual(answer['results'][0]['locator']['fallback_reasons'], ['label_catalog_scope_unavailable'])

    def test_both_empty_merge_reasons_in_order(self):
        hospital = Mock(return_value=dict(results=[], reason_codes=['no_drug_label', 'label_catalog_unavailable']))
        answer = labels.provider(hospital=hospital, package=self.package(record()))({'name': '乙药片'}, {})
        self.assertEqual(answer, dict(results=[], reason_codes=['no_drug_label', 'label_catalog_unavailable']))

    def test_uninstalled_package(self):
        hospital = Mock(return_value=dict(results=[], reason_codes=['label_unconfirmed']))
        self.assertEqual(labels.provider(hospital=hospital)({'name': '甲药片'}, {}),
                         dict(results=[], reason_codes=['label_unconfirmed', 'label_package_unavailable']))
        self.assertEqual(labels.provider()({}, {})['reason_codes'], ['label_package_unavailable'])

    def test_cache_queries_once_and_return_values_are_isolated(self):
        package = self.package(record())
        hospital = Mock(return_value=dict(results=[], reason_codes=['no_drug_label']))
        provide = labels.provider(hospital=hospital, package=package)
        with patch.object(package, 'find', wraps=package.find) as find:
            first = provide({'name': '甲药片', 'route': 'po'}, {'sections': ['用法用量']})
            expected = deepcopy(first)
            first['results'][0]['locator']['fallback_reasons'].append('changed')
            second = provide({'route': 'po', 'name': '甲药片'}, {'sections': ['用法用量'], 'other': True})
            self.assertEqual(second, expected)
            self.assertEqual((hospital.call_count, find.call_count), (1, 1))
            provide({'name': '甲药片', 'route': 'po'}, {'sections': ['禁忌']})
            self.assertEqual((hospital.call_count, find.call_count), (2, 2))

    def test_hospital_factory_freezes_all_rows_once_and_uses_real_constructor(self):
        conn, registry = Mock(), Mock()
        rows = [labels.row({'name': '甲药片'}), labels.row({'name': '乙药注射液'})]
        with patch.object(label_catalog, 'freeze') as freeze:
            reader = labels.hospital_reader(conn, run_id='run1', actor='actor1', registry=registry, rows=rows)
        freeze.assert_called_once_with(conn, 'run1', 'actor1', rows)
        self.assertIsInstance(reader, label_sections.LabelReader)
        self.assertIs(reader.conn, conn)
        self.assertIs(reader.registry, registry)
        self.assertEqual((reader.run_id, reader.actor), ('run1', 'actor1'))

    def test_optional_approval_binding_keeps_old_binding_valid(self):
        self.assertIn(('approval_number', '批准文号', False), tools.get('drug_label').inputs)
        for value in ({'name': '名称'}, {'name': '名称', 'approval_number': '文号'}):
            self.assertEqual(validate_tool_bindings({'drug_label': value}), {'drug_label': value})

    def test_basis_collect_consumes_real_package_fallback_and_missing_reasons(self):
        package = self.package(record())
        hospital = Mock(return_value=dict(results=[], reason_codes=['label_catalog_scope_unavailable']))
        provide = labels.provider(hospital=hospital, package=package)
        units = [Unit('u1', 'g1', '条目一', {'名称': '甲药片', '文号': 'H00000001'}, {}),
                 Unit('u2', 'g1', '条目二', {'名称': '乙药片'}, {})]
        delivered, gaps = basis.collect(targets=[('c1', 'u1'), ('c1', 'u2'), ('c2', 'u1')], units=units,
            groups=[Group('g1', '组1', ('u1', 'u2'))],
            check_items=[CheckItem('c1', '检查一', '核对名称', 's1', ('drug_label',)),
                         CheckItem('c2', '检查二', '核对名称', 's1', ('drug_label',))],
            tool_bindings={'drug_label': {'name': '名称', 'approval_number': '文号'}},
            tool_options={'drug_label': {'sections': ['用法用量']}},
            providers={'drug_label': provide}, kb_search=lambda query, top_k: [])
        self.assertEqual(len(delivered), 1)
        item = delivered[0]
        self.assertEqual((item.basis_id, item.kind, item.section, item.text), ('b1', 'label', '用法用量', '整节说明一'))
        self.assertIn('〔批准文号一致〕', item.title)
        self.assertEqual(item.locator['fallback_reasons'], ['label_catalog_scope_unavailable'])
        self.assertEqual(gaps['module_missing'], {'drug_label': {'u2': ['label_catalog_scope_unavailable', 'no_drug_label']}})
        self.assertEqual(hospital.call_count, 2)


if __name__ == '__main__':
    unittest.main()
