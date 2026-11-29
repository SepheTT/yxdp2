"""Synthetic export construction and read-only package queries."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.services import label_library as labels
from scripts.labels.build_label_package import _JSONStream, _json_records, build


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.json'
        self.out = self.root / 'package'
        self.records = [self.record('1', '甲药片', '通过'),
                        self.record('2', '乙药注射液', '已修正'),
                        self.record('3', '丙药口服溶液', '剔除'),
                        self.record('4', '甲药片', '待确认')]
        self.write_source()

    def record(self, record_id, name, conclusion):
        return {
            '主表': {'来源网站': 'site_a', '记录ID': record_id, '通用名称': name,
                   '商品名称': '名称甲', '英文名称': 'Name A', '企业名称': '某甲公司',
                   '持有人名称': '某甲公司', '剂型': '片剂',
                   '来源URL': 'https://example.invalid/labels/' + record_id,
                   '抓取时间': '2026-10-01T00:00:00Z', '核准日期': '2025-01-01',
                   '说明书修订日期': '2026-01-01', '用法用量': '整节说明一',
                   '禁忌': '整节说明二', '药物相互作用': '整节说明三',
                   '原始JSON': {'ignored': '忽略'}, '联系电话': '000', '价格': 1},
            '规格列表': [{'序号': 1, '规格': '10mg'}],
            '章节条目': [{'字段名': '用法用量', '条目序号': 1, '内容': '条目二',
                       '表格JSON': [['列一', '列二'], ['值一', '值二']]},
                      {'字段名': '用法用量', '条目序号': 0, '内容': '条目一',
                       '表格JSON': None}],
            '批准文号列表': [{'序号': 1, '规格': '10mg', '文号类型': '国药准字',
                          '批准文号': '国药准字 h 00000001', '原文': '国药准字 h 00000001'}],
            '分类路径': [{'一级分类': '一级甲', '二级分类': '二级甲', '三级分类': '三级甲',
                       '成分ID': 'component_a', '成分名称': '甲药', '英文名称': 'Component A'},
                      {'一级分类': '一级甲', '二级分类': '二级甲', '三级分类': '三级乙',
                       '成分ID': 'component_a', '成分名称': '甲药', '英文名称': 'Component A'}],
            '质检': {'结论': conclusion}, '质检问题': [], '修正记录': [], '标签': [],
        }

    def write_source(self):
        self.source.write_text(json.dumps({'meta': {'db': 'synthetic_export'},
                                           '说明书': self.records}, ensure_ascii=False), encoding='utf-8')

    def package(self):
        build(self.source, self.out, package_version='test-v1')
        package = labels.load(self.out)
        self.addCleanup(package.close)
        return package

    def manifest(self, out=None):
        return json.loads(((out or self.out) / 'manifest.json').read_text(encoding='utf-8'))

    def test_counts_manifest_and_selected_fields(self):
        package = self.package()
        manifest = self.manifest()
        self.assertEqual(manifest['schema'], 'label_package/v1')
        self.assertEqual(manifest['counts'], dict(labels=2, skipped_by_qc={'剔除': 1, '待确认': 1},
                                                  sections=6, items=4, approvals=2, ingredients=1))
        self.assertEqual(manifest['source'], dict(database='synthetic_export', websites=['site_a']))
        self.assertEqual(manifest['data_license'], '未确认（待商务确认）')
        self.assertEqual(manifest['input_sha256'], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(manifest['sqlite_sha256'], hashlib.sha256((self.out / 'labels.sqlite').read_bytes()).hexdigest())
        self.assertTrue(manifest['built_at'])
        row = package.by_name('甲药片')[0]
        self.assertEqual(row['label_id'], 'site_a:1')
        self.assertEqual(row['manufacturer'], '某甲公司')
        self.assertEqual(row['qc_result'], '通过')
        self.assertEqual(row['revised_at'], '2026-01-01')
        approval = package.conn.execute('SELECT * FROM approvals LIMIT 1').fetchone()
        self.assertEqual((approval['specification'], approval['approval_type'], approval['approval_number'],
                          approval['original']), ('10mg', '国药准字', 'H00000001', '国药准字 h 00000001'))
        ingredient = package.conn.execute('SELECT * FROM ingredients').fetchone()
        self.assertEqual(tuple(ingredient), ('component_a', '甲药', 'Component A'))
        self.assertEqual(package.conn.execute('SELECT COUNT(*) FROM label_ingredients').fetchone()[0], 2)
        self.assertEqual(package.conn.execute('SELECT COUNT(*) FROM label_categories').fetchone()[0], 4)
        self.assertEqual(package.conn.execute('SELECT specification FROM specs LIMIT 1').fetchone()[0], '10mg')
        columns = {r[1] for r in package.conn.execute('PRAGMA table_info(labels)')}
        self.assertTrue({'原始JSON', '联系电话', '传真', '价格'}.isdisjoint(columns))
        self.assertEqual({r[0] for r in package.conn.execute('SELECT DISTINCT section FROM sections')},
                         {'用法用量', '禁忌', '药物相互作用'})
        self.assertNotIn('忽略', '\n'.join(package.conn.iterdump()))

    def test_qualified_names_are_exact_and_omitted_variant_is_ambiguous(self):
        self.records = [self.record(str(i), name, '通过') for i, name in enumerate([
            '某药片(I)', '某药片（II）', '注射用紫杉醇(白蛋白结合型)',
            '注射用紫杉醇(脂质体)', '注射用某药(冻干型)', '复方氨基酸注射液(9AA)'])]
        self.write_source()
        package = self.package()
        for i, record in enumerate(self.records):
            name = record['主表']['通用名称']
            found = package.find(dict(name=name), ['用法用量'])
            self.assertEqual(found['selection']['label_id'], 'site_a:' + str(i))
            self.assertEqual(found['selection']['level'], 'name')
        for stem in ('某药片', '注射用紫杉醇'):
            found = package.find(dict(name=stem), ['用法用量'])
            self.assertEqual(found['results'], [])
            self.assertEqual(found['reason_codes'], ['needs_product_confirmation'])

    def test_classification_variants_do_not_supply_product_directions(self):
        from app.services.check_runner.basis import _source_row
        from app.services.check_runner.labels import provider
        from app.services.tool_runtime import reference_data_tools as tools
        from tests.unit.test_reference_data_tools import registry

        self.records = [self.record(str(i), name, '通过') for i, name in enumerate((
            '合成甲注射液', '注射用合成乙', '合成丙注射液', '注射用合成丙', '合成丁注射液'), 1)]
        for record in self.records:
            ingredient = labels.name_form(record['主表']['通用名称'])[0]
            record['主表']['成份'] = '合成成份'
            for category in record['分类路径']:
                category.update(成分ID=ingredient, 成分名称=ingredient)
        self.write_source()
        package = self.package()
        sections = ['成分', '用法用量', '规格']
        for name, level, label in (
                ('０．９％合成甲注射液', 'name_variant', '1'),
                ('（10mg）合成甲注射液', 'name_variant', '1'),
                ('100ml:5g合成甲注射液', 'name_variant', '1'),
                ('5-合成甲注射液', None, None),
                ('合成乙注射液', 'form_variant', '2'),
                ('10mg注射用合成乙', 'name_variant', '2'),
                ('注射用合成丁', 'form_variant', '5'),
                ('合成丙注射液', 'name', '3')):
            with self.subTest(name=name):
                found = package.find(dict(name=name, route='静脉滴注'), sections, allow_variants=True)
                self.assertEqual(found['selection'].get('level'), level)
                self.assertEqual(found['selection'].get('label_id'), 'site_a:' + label if label else None)
                if level not in labels.VARIANT_LEVELS:
                    continue
                self.assertEqual([h['section'] for h in found['results']], ['成分'])
                refs = registry()
                with patch.object(tools, 'label_package', return_value=(package, [])):
                    dose = tools.label_sections(dict(name=name, sections=['用法用量', '规格']), refs)
                dose_hits = dose['results']
                if level != 'form_variant':
                    self.assertEqual(dose_hits, [])
                    self.assertEqual(refs.delivery_windows, {})
                    continue
                hit, = dose_hits
                checker_hit, = provider(package=package)(dict(name=name), dict(sections=['用法用量']))['results']
                for delivery in (hit, _source_row(checker_hit, 'label')):
                    self.assertEqual(delivery['locator']['level'], 'ingredient')
                    self.assertEqual(delivery['locator']['label_id'], found['selection']['label_id'])
                    self.assertIn('仅成分一致，非同一产品，仅供参考', delivery['title'])
                    self.assertTrue(delivery['source_ref'])
                self.assertEqual(hit['match_level'], labels.LEVEL_LABEL['ingredient'])
                self.assertIn(hit['source_ref'], refs.delivery_windows)
        for product in (dict(name='合成乙注射液', route='口服'),
                        dict(name='合成乙注射液', approval_number='H00000001'),
                        dict(name='合成乙注射液', ingredient_qualifier='合成改型'),
                        dict(name='合成乙注射液', dosage_form='口服溶液')):
            disabled = package.find(product, sections)
            self.assertEqual(package.find(product, sections, allow_variants=True), disabled)

    def test_variants_require_unqualified_name_and_compatible_form_or_route(self):
        self.records = [self.record('1', '合成甲注射液', '通过'),
                        self.record('2', '合成乙注射液（含氯化钠）', '通过')]
        self.write_source()
        package = self.package()
        for row in (
                dict(name='5%合成甲注射液（含氯化钠）', route='静滴'),
                dict(name='5%合成甲注射液（不含防腐剂）', route='静滴'),
                dict(name='5%合成乙注射液', route='静滴'),
                dict(name='10mg合成甲')):
            with self.subTest(row=row):
                self.assertEqual(package.find(row, ['禁忌'], allow_variants=True),
                                 package.find(row, ['禁忌']))
        for row in (dict(name='10mg合成甲', route='静滴'),
                    dict(name='5%合成甲注射液（集采）', route='肌肉注射')):
            with self.subTest(row=row):
                self.assertEqual(package.find(row, [], allow_variants=True)['selection']['level'], 'name_variant')

    def test_variants_require_a_positively_compatible_route(self):
        self.records = [self.record('1', '合成甲注射液', '通过'),
                        self.record('2', '注射用合成乙', '通过')]
        self.write_source()
        package = self.package()
        for name, level in (('5%合成甲注射液', 'name_variant'), ('5%合成乙注射液', 'form_variant')):
            for route in ('静脉滴注', '静滴', '静注', 'iv', '肌注', '肌肉注射', '皮下', '泵入', '封管'):
                with self.subTest(name=name, route=route):
                    found = package.find(dict(name=name, route=route), [], allow_variants=True)
                    self.assertEqual(found['selection'].get('level'), level)
            for route in (None, '外用', '涂患处', '口服', '静滴后口服', '未知途径'):
                with self.subTest(name=name, route=route):
                    found = package.find(dict(name=name, route=route), ['成份'], allow_variants=True)
                    self.assertEqual(found['reason_codes'], ['no_drug_label'])
                    self.assertFalse(found['results'])
        row = dict(name='5%合成甲注射液', route='静滴', route_raw='涂患处')
        self.assertEqual(package.find(row, ['成份'], allow_variants=True), package.find(row, ['成份']))

    def test_missing_and_empty_qc_are_excluded(self):
        del self.records[0]['质检']
        self.records[1]['质检'] = None
        self.write_source()
        package = self.package()
        self.assertEqual(package.by_approval('H00000001'), [])
        self.assertEqual(self.manifest()['counts']['skipped_by_qc'], {'剔除': 1, '待确认': 1, '未提供': 2})

    def test_duplicate_identity_rejected_and_no_partial_package(self):
        self.records.append(deepcopy(self.records[0]))
        self.write_source()
        with self.assertRaisesRegex(ValueError, '^label_duplicate_id$'):
            build(self.source, self.out, package_version='test-v1')
        self.assertFalse((self.out / 'labels.sqlite').exists())
        self.assertFalse((self.out / 'manifest.json').exists())

    def test_same_record_id_on_another_site_is_distinct(self):
        self.records[1]['主表'].update({'来源网站': 'site_b', '记录ID': '1'})
        self.write_source()
        package = self.package()
        self.assertEqual([r['label_id'] for r in package.by_approval('H00000001')], ['site_a:1', 'site_b:1'])
        self.assertEqual(self.manifest()['source']['websites'], ['site_a', 'site_b'])

    def test_deterministic_and_jsonl_equivalent(self):
        self.package()
        second, third = self.root / 'second', self.root / 'third'
        build(self.source, second, package_version='test-v2')
        jsonl = self.root / 'source.jsonl'
        jsonl.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in self.records) + '\n', encoding='utf-8')
        build(jsonl, third, package_version='test-v1')
        self.assertEqual((self.out / 'labels.sqlite').read_bytes(), (second / 'labels.sqlite').read_bytes())
        self.assertEqual((self.out / 'labels.sqlite').read_bytes(), (third / 'labels.sqlite').read_bytes())
        self.assertEqual(self.manifest()['counts'], self.manifest(third)['counts'])
        self.assertIsNone(self.manifest(third)['source']['database'])

    def test_existing_database_is_not_overwritten(self):
        self.out.mkdir()
        database = self.out / 'labels.sqlite'
        database.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            build(self.source, self.out, package_version='test-v1')
        self.assertEqual(database.read_bytes(), b'keep')

    def test_queries_and_section_item_precedence(self):
        package = self.package()
        self.assertEqual(len(package.by_approval('国药准字 h 00000001')), 2)
        self.assertEqual(len(package.by_name('甲药片')), 1)
        self.assertEqual(package.by_name('名称不存在'), [])
        self.assertEqual(package.by_approval('H00000009'), [])
        items = package.section('site_a:1', '用法用量')
        self.assertEqual([r['item_no'] for r in items], [0, 1])
        self.assertEqual(items[1]['table_json'], [['列一', '列二'], ['值一', '值二']])
        self.assertEqual(package.section('site_a:1', '禁忌'), '整节说明二')
        self.assertIsNone(package.section('site_a:1', '缺少小节'))
        self.assertIsNone(package.section('missing', '禁忌'))
        self.assertEqual(package.version, 'test-v1')
        for text in ('synthetic_export', 'site_a', 'test-v1', '未确认（待商务确认）'):
            self.assertIn(text, package.source_label)

    def test_no_configuration_and_environment_path(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(labels.load())
        package = self.package()
        with patch.dict(os.environ, {'CHECK_RUNNER_LABEL_PACKAGE': str(self.out)}):
            self.assertIs(labels.load(), package)

    def test_tampered_and_missing_database_rejected(self):
        build(self.source, self.out, package_version='test-v1')
        database = self.out / 'labels.sqlite'
        database.write_bytes(database.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, '^label_package_hash_mismatch$'):
            labels.load(self.out)
        database.unlink()
        with self.assertRaisesRegex(ValueError, '^label_package_hash_mismatch$'):
            labels.load(self.out)

    def test_cached_load_hashes_only_once_and_close_allows_reload(self):
        build(self.source, self.out, package_version='test-v1')
        with patch.object(labels.hashlib, 'sha256', wraps=hashlib.sha256) as digest:
            package = labels.load(self.out)
            self.addCleanup(package.close)
            self.assertIs(labels.load(self.out / '.'), package)
            self.assertEqual(digest.call_count, 1)
        package.close()
        reloaded = labels.load(self.out)
        self.addCleanup(reloaded.close)
        self.assertEqual(len(reloaded.by_name('甲药片')), 1)

    def test_concurrent_loads_share_one_verification(self):
        build(self.source, self.out, package_version='test-v1')
        with patch.object(labels.hashlib, 'sha256', wraps=hashlib.sha256) as digest:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = list(pool.map(labels.load, [self.out, self.out]))
            self.addCleanup(first.close)
            self.assertIs(first, second)
            self.assertEqual(digest.call_count, 1)

    def test_changed_manifest_hash_cannot_reuse_cache(self):
        self.package()
        manifest = self.manifest()
        manifest['sqlite_sha256'] = '0' * 64
        (self.out / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '^label_package_hash_mismatch$'):
            labels.load(self.out)

    def test_read_only_and_worker_thread_queries(self):
        package = self.package()
        with self.assertRaises(sqlite3.OperationalError):
            package.conn.execute('DELETE FROM labels')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(package.by_name, ['甲药片', '乙药注射液']))
        self.assertEqual([len(r) for r in results], [1, 1])

    def test_command_line_prints_counts(self):
        result = subprocess.run([sys.executable, 'scripts/labels/build_label_package.py',
                                 '--source', str(self.source), '--out', str(self.out),
                                 '--package-version', 'test-v1'], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), self.manifest()['counts'])

    def test_json_and_jsonl_merged_ids_do_not_change_existing_export_fields(self):
        record = self.records[0]
        baseline = self.package()
        record['主表']['合并来源记录ID'] = ['r1', 'r2']
        for suffix in ('json', 'jsonl'):
            with self.subTest(format=suffix):
                source = self.root / f'merged.{suffix}'
                source.write_text(json.dumps({'说明书': [record]} if suffix == 'json' else record))
                out = self.root / suffix
                build(source, out, package_version='merged-test')
                with sqlite3.connect(out / 'labels.sqlite') as conn:
                    merged, = conn.execute('SELECT merged_record_ids FROM labels').fetchone()
                    self.assertEqual(json.loads(merged), ['r1', 'r2'])
                    for table in ('labels', 'sections', 'items', 'approvals', 'specs',
                                  'label_categories', 'label_ingredients'):
                        actual = conn.execute(f'SELECT * FROM {table} WHERE label_id=?', ('site_a:1',)).fetchall()
                        expected = [tuple(r) for r in baseline.conn.execute(
                            f'SELECT * FROM {table} WHERE label_id=?', ('site_a:1',))]
                        if table == 'labels':
                            actual, expected = [r[:-1] for r in actual], [r[:-1] for r in expected]
                        self.assertEqual(actual, expected)

    def test_excel_indexes_only_approval_numbers_and_preserves_original_column(self):
        from openpyxl import Workbook
        source = self.root / 'approvals.xlsx'
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = '说明书'
        sheet.append(('来源网站', '记录ID', '通用名称', '批准文号', '是否主版本', '版本组', 'QC状态', '用法用量'))
        cases = [
            ('磷酸氟达拉滨片', '进口药品注册标准 JX20090049', [], ['JX20090049']),
            ('合成甲片', 'H20000079', ['H20000079'], []),
            ('合成乙片', '国药准字Ｈ２０００００８０', ['H20000080'], []),
            ('合成丙片', '国药准字H20000081；进口药品注册证号：H20000082、H20000083；'
             '执行标准：\nH20000084、H20000085；批号：H20000086；医药产品注册证号 HC20000087；'
             'H20000088（注册标准）',
             ['H20000081', 'H20000082', 'H20000083', 'HC20000087'],
             ['H20000084', 'H20000085', 'H20000086', 'H20000088']),
            ('厄多司坦胶囊', '0.15g国药准字H20030907 0.3g国药准字H20020410',
             ['H20030907', 'H20020410'], []),
            ('注射用顺铂', '国药准字 H20073652国药准字 H20073653', ['H20073652', 'H20073653'], []),
            ('合成丁片', '0.15gH20000089 0.3gH20000090；执行标准0.15g国药准字H20000091',
             [], ['H20000089', 'H20000090', 'H20000091']),
        ]
        for index, (name, original, _, _) in enumerate(cases):
            sheet.append(('site_a', str(index), name, original, '是', str(index), '通过', '合成原文'))
        workbook.save(source)
        build(source, self.out, package_version='approvals-test')
        package = labels.load(self.out)
        self.addCleanup(package.close)
        for index, (name, original, accepted, rejected) in enumerate(cases):
            self.assertEqual(package.section(f'site_a:{index}', '批准文号'), original)
            for number in [*accepted, *rejected]:
                with self.subTest(number=number):
                    found = package.find(dict(name=name, approval_number=number), ['用法用量'], exact_approval=True)
                    self.assertEqual(found['selection'].get('level'), 'approval' if number in accepted else None)

    def test_flat_export_preserves_versions_sections_and_verified_approvals(self):
        main = dict(self.records[0]['主表'], 是否主版本=True, 版本组='group-a',
                    规格='口服液每支装10ml；片剂；每片重0.5g',
                    批准文号='0.25g国药准字H20030907国药准字H20030908；进口药品注册标准 JX20090049')
        older = dict(main, 记录ID='2', 是否主版本=False, 用法用量='旧版原文',
                     批准文号='进口药品注册证号H20030909')
        first = dict(main, 质检={'结论': '已修正'},
                     规格列表=[{'序号': 1, '规格': '25g'}, {'序号': 2, '规格': '0.5g'}],
                     批准文号列表=[
                         {'序号': index, '批准文号': number, '文号类型': '国药准字', '规格': '0.25g'}
                         for index, number in enumerate(('H20030907', 'JX20090049', 'H20030910'), 1)
                     ], 章节条目=[
                         {'字段名': '用法用量', '条目序号': 0, '内容': '更短的旧文字', '表格JSON': None},
                         {'字段名': '用法用量', '条目序号': 0, '内容': '重复的旧文字', '表格JSON': None},
                         {'字段名': '警告', '条目序号': 0, '内容': '表格原文', '表格JSON': [['项', '值']]},
                         {'字段名': '警告', '条目序号': 1, '内容': '同名章节的另一条'},
                     ])
        second = dict(older, 质检={'结论': '通过'}, versionStatus='current', defaultSearchable=True)
        self.source.write_text(json.dumps({'meta': {'导出时间': '2026-11-23', '说明书数': 2},
                                           '说明书': [first, second]}, ensure_ascii=False), encoding='utf-8')
        with patch.object(_JSONStream, 'chunk_size', 13):
            package = self.package()
        manifest = self.manifest()
        self.assertEqual(manifest['source']['exported_at'], '2026-11-23')
        self.assertEqual(manifest['input_sha256'], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(manifest['counts']['primary_labels'], 1)
        product = dict(name=main['通用名称'])
        self.assertEqual(package.find(product, ['用法用量'])['results'][0]['text'], main['用法用量'])
        self.assertEqual(package.section('site_a:1', '批准文号'), main['批准文号'])
        self.assertEqual([item['content'] for item in package.section('site_a:1', '警告')],
                         ['表格原文', '同名章节的另一条'])
        self.assertEqual(package.find(dict(product, specification='0.5g'), ['规格'])['selection']['level'], 'name')
        self.assertEqual(package.find(dict(product, specification=main['规格']), ['规格'])['selection']['level'],
                         'name_spec')
        detail = package.browse_detail('site_a:1')
        self.assertEqual(detail['specs'], [main['规格']])
        self.assertEqual(detail['source_metadata']['specification_variants'], ['0.5g'])
        for number, label_id in [('H20030907', 'site_a:1'), ('H20030908', 'site_a:1'),
                                 ('H20030909', 'site_a:2'), ('JX20090049', None), ('H20030910', None)]:
            with self.subTest(approval=number):
                found = package.find(dict(product, approval_number=number), ['用法用量'], exact_approval=True)
                self.assertEqual(found['selection'].get('label_id'), label_id)
        self.assertEqual(package.conn.execute('SELECT specification FROM approvals WHERE approval_number=?',
                                              ('H20030907',)).fetchone()[0], '0.25g')

    def test_flat_categories_prefer_record_paths_and_reject_unverified_site_categories(self):
        tree = [{'分类名称': '大类', '子分类': [
            {'分类名称': '小类', '子分类': [
                {'分类名称': '甲类', '成分': [{'成分名称': '甲药'}]},
                {'分类名称': '乙类', '成分': [{'成分名称': '碰撞药'}]},
                {'分类名称': '丙类', '成分': [{'成分名称': '碰撞药'}]},
            ]}
        ]}]
        records = []
        for number, name, printed in [(1, '甲药片', '大类 > 小类 > 乙类'),
                                      (2, '乙药片', '大类 > 小类 > 乙类'),
                                      (3, '甲药片', '药品说明书查询'),
                                      (4, '碰撞药片', '药品说明书查询')]:
            records.append(dict(self.records[0]['主表'], 记录ID=str(number), 通用名称=name,
                                是否主版本=True, 分类=printed, 质检={'结论': '通过'}))
        records[0]['分类路径'] = [
            {'一级分类': '大类', '二级分类': '小类', '三级分类': '实录类',
             '成分ID': 'explicit-1', '成分': '甲药', '更深层级': ['甲子类']},
            {'一级分类': '大类', '三级分类': '另一实录类', '成分ID': 'explicit-1', '成分': '甲药'},
        ]
        self.source.write_text(json.dumps({'说明书': records, '分类树': tree}), encoding='utf-8')
        package = self.package()
        path = lambda i: package.section(f'site_a:{i}', '分类路径')
        self.assertIn('分类来源：导出分类路径', path(1))
        self.assertIn('更深层级：甲子类', path(1))
        self.assertIn('三级分类：另一实录类', path(1))
        self.assertNotIn('三级分类：乙类', path(1))
        self.assertIsNone(path(2))
        self.assertEqual(package.browse_detail('site_a:2')['source_metadata']['source_category'],
                         '大类 > 小类 > 乙类')
        self.assertIsNone(path(3))
        self.assertIsNone(package.section('site_a:3', '分类树参考'))
        checked = package.find(dict(name='甲药片'), ['分类树参考'])
        self.assertEqual(checked['reason_codes'], ['section_heading_missing'])
        self.assertEqual(checked['results'], [])
        hint = package.browse_detail('site_a:3')['source_metadata']['classification_tree_reference']
        self.assertIn('该索引未核实本产品分类', hint)
        self.assertIn('三级分类：甲类', hint)
        self.assertIsNone(path(4))
        self.assertIsNone(package.browse_detail('site_a:4')['source_metadata']['classification_tree_reference'])
        self.assertEqual(package.browse_detail('site_a:3')['ingredients'], [])
        self.assertEqual(self.manifest()['counts']['classified_labels'], 1)
        early_tree = self.root / 'tree-first'
        self.source.write_text(json.dumps({'分类树': tree, '说明书': records}), encoding='utf-8')
        rebuilt = build(self.source, early_tree, package_version='test-v1')
        self.assertEqual(rebuilt['sqlite_sha256'], self.manifest()['sqlite_sha256'])

    def test_json_envelope_keeps_only_fields_used_by_builder(self):
        data = {'extra_before': {'ignored': 'a' * 1024}, '说明书': [{'kept': 1}],
                'extra_after': ['b' * 1024], 'meta': {'说明书数': 1}}
        envelope = {}
        self.assertEqual(list(_json_records(StringIO(json.dumps(data)), envelope)), data['说明书'])
        self.assertEqual(envelope, {'meta': data['meta']})

    def test_truncated_flat_export_and_wrong_count_never_publish(self):
        row = dict(self.records[0]['主表'], 是否主版本=True, 质检={'结论': '通过'})
        data = json.dumps({'meta': {'说明书数': 2}, '说明书': [row]}, ensure_ascii=False)
        for bad_data, error in [(data[:-1], 'label_json_invalid_envelope'),
                                (data + ' x', 'label_json_invalid_envelope'),
                                (data, 'label_json_record_count_mismatch'),
                                ('{"extra":"' + 'x' * 8192 + '","说明书":[]}', 'label_json_value_too_large')]:
            with self.subTest(error=error):
                self.source.write_text(bad_data, encoding='utf-8')
                with patch.object(_JSONStream, 'chunk_size', 256), patch.object(_JSONStream, 'max_value_size', 4096), \
                        self.assertRaisesRegex(ValueError, error):
                    build(self.source, self.out, package_version='flat-test')
                self.assertFalse(self.out.exists())
                self.assertFalse(list(self.root.glob('.label-build-*')))

    def test_exact_approval_does_not_mix_distinct_printed_authorities(self):
        self.records = [self.record(str(index), '合成甲片', '通过') for index in range(3)]
        for record, kind in zip(self.records, ('', '国药准字', '进口药品注册证号')):
            number = kind + 'H20100631'
            record['批准文号列表'][0].update(批准文号=number, 文号类型=kind, 原文=number)
        self.write_source()
        package = self.package()
        for approval, label_id in [('H20100631', None), ('国药准字H20100631', 'site_a:1'),
                                   ('进口药品注册证号H20100631', 'site_a:2'),
                                   ('医药产品注册证号H20100631', None)]:
            with self.subTest(approval=approval):
                result = package.find(dict(name='合成甲片', approval_number=approval), ['用法用量'], exact_approval=True)
                self.assertEqual(result['selection'].get('label_id'), label_id)
        unmatched = package.find(dict(name='合成甲片', approval_number='医药产品注册证号H20100631'), ['用法用量'])
        self.assertEqual(unmatched['selection']['level'], 'name')

    def test_excel_build_reads_all_parts_and_prefers_primary_within_match_level(self):
        from openpyxl import Workbook

        headers = ('来源网站', '记录ID', '通用名称', '规格', '批准文号', '是否主版本', '版本组',
                   '合并来源记录ID', '来源URL', 'QC状态', '成份', '药理毒理', '一级分类', '二级分类', '三级分类', '成分')
        raw = self.root / 'raw'
        raw.mkdir()
        current = ('example', '2', '示例甲片', '10mg', '国药准字H00000001', '是', 'group-a',
                   '1', 'https://example.invalid/2', '通过', '主版成份', None,
                   '一级甲', '二级甲', '三级甲', '示例成分')
        older = ('example', '1', '示例甲片', '20mg', '国药准字H00000001；进口药品注册证号：H00000002',
                 '否', 'group-a', None, 'https://example.invalid/1', '已修正', '旧版成份', '旧版药理毒理')
        unknown_form = ('example', '3', '示例乙', None, '非文号文字', '是', 'group-b', None, None, '通过')
        parts = [raw / 'first.xlsx', raw / 'second.xlsx']
        for path, rows in zip(parts, [[current], [older, unknown_form]]):
            workbook = Workbook(write_only=True)
            sheet = workbook.create_sheet('说明书')
            sheet.append(headers)
            for row in rows:
                sheet.append(row)
            workbook.save(path)
        manifest = build(raw, self.out, package_version='excel-v1')
        self.assertEqual((manifest['counts']['labels'], manifest['counts']['primary_labels'],
                          manifest['counts']['approval_numbers'], manifest['counts']['classified_labels']), (3, 2, 2, 1))
        self.assertEqual(manifest['counts']['nonempty_sections']['成份'], 2)
        self.assertEqual(manifest['source']['files'], [
            dict(name=p.name, sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in parts])
        other = self.root / 'explicit'
        build(parts, other, package_version='excel-v2')
        self.assertEqual(self.manifest(other)['sqlite_sha256'], manifest['sqlite_sha256'])
        package = labels.load(self.out)
        self.addCleanup(package.close)

        product = dict(name='示例甲片')
        picked = package.find(product, ['成份', '药理毒理', '分类路径'])
        self.assertEqual(picked['selection']['missing_sections'], ['药理毒理'])
        self.assertEqual(picked['selection']['label_id'], 'example:2')
        self.assertEqual(picked['results'][0]['text'], '主版成份')
        self.assertIn('三级分类：三级甲', picked['results'][1]['text'])
        same_approval = package.find(dict(product, approval_number='H00000001'), ['成份'], exact_approval=True)
        self.assertEqual(same_approval['selection']['label_id'], 'example:2')
        older_match = package.find(dict(product, approval_number='进口药品注册证号：H00000002'), ['药理毒理'])
        [hit] = older_match['results']
        self.assertEqual(hit['locator']['level'], 'approval')
        self.assertEqual(hit['locator']['label_version'], dict(is_primary=False, version_group='group-a',
                         record_id='1', source_url='https://example.invalid/1'))
        self.assertIn('非主版本', hit['title'])
        self.assertEqual(package.find(dict(product, specification='20mg'), ['成份'])['selection']['level'], 'name_spec')
        self.assertFalse(package.find(dict(product, approval_number='H00000003'), ['成份'], exact_approval=True)['results'])
        self.assertEqual(package.by_name('示例甲片')[1]['merged_record_ids'], '1')
        self.assertEqual(package.by_name('示例甲片')[1]['dosage_form'], '片')
        self.assertEqual(package.by_name('示例甲片')[0]['qc_result'], '已修正')
        self.assertIsNone(package.by_name('示例乙')[0]['dosage_form'])
        self.assertEqual(package.section('example:3', '批准文号'), '非文号文字')
        self.assertEqual(package.by_approval('非文号文字'), [])


if __name__ == '__main__':
    unittest.main()
