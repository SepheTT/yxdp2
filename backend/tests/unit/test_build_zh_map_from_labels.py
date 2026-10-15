"""Offline mapping from synthetic label packages to synthetic DDInter snapshots."""
import csv
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from scripts.ddi.build_ddi_package import build as build_ddi
from scripts.labels.build_label_package import build as build_labels


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.names = self.root / 'names.txt'
        self.names.write_text('甲药片\n', encoding='utf-8')
        self.snapshot = self.root / 'ddi.json'
        self.snapshot.write_text(json.dumps(dict(
            drugs=[dict(id='1', name='Component A'), dict(id='2', name='Component B')],
            interactions=[['1', '2', 'Major', 'm1']], mechanisms={'m1': {'text': '合成说明'}},
        )), encoding='utf-8')
        self.manual = self.root / 'manual.csv'
        self.write_csv(self.manual, [], ['zh_name', 'ingredients_en', 'confirmed_by', 'note'])
        self.out = self.root / 'zh-map.csv'
        self.report = self.root / 'report.md'
        self.package = self.root / 'labels'

    def write_csv(self, path, rows, fields):
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def record(self, number='1', name='甲药片', english='Component A', ingredient='甲药'):
        return {'主表': {'来源网站': 'synthetic', '记录ID': number, '通用名称': name,
                       '企业名称': '某甲公司', '剂型': '注射液' if '注射' in name else '片'},
                '规格列表': [{'序号': 1, '规格': '10mg'}],
                '批准文号列表': [{'序号': 1, '规格': '10mg', '文号类型': '国药准字',
                              '批准文号': 'H00000001'}],
                '分类路径': [{'成分ID': 'component-' + number, '成分名称': ingredient,
                           '英文名称': english}], '质检': {'结论': '通过'}}

    def build_package(self, records=None):
        source = self.root / 'labels.json'
        source.write_text(json.dumps({'说明书': records or [self.record()]}, ensure_ascii=False),
                          encoding='utf-8')
        build_labels(source, self.package, package_version='synthetic-v1')

    def generate(self):
        from scripts.ddi.build_zh_map_from_labels import build
        build(self.names, self.package, self.snapshot, self.manual, self.out, self.report)
        with self.out.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        return rows, self.report.read_text(encoding='utf-8')

    def test_three_matching_levels_and_canonical_ddinter_spelling(self):
        self.build_package([self.record(english='cOmPoNeNt a')])
        self.names = self.root / 'names.csv'
        for extra, level in [({'approval_number': 'H00000001'}, 'approval'),
                             ({'specification': '10mg'}, 'name_spec'), ({}, 'name')]:
            with self.subTest(level=level):
                self.write_csv(self.names, [dict(zh_name='甲药片', **extra)],
                               ['zh_name', 'approval_number', 'specification'])
                rows, report = self.generate()
                self.assertEqual(json.loads(rows[0]['ingredients_en']), ['Component A'])
                self.assertEqual(rows[0]['confirmed_by'], '自动：说明书库 synthetic-v1')
                self.assertIn(level, rows[0]['note'])
                self.assertIn('synthetic:1', rows[0]['note'])
                self.assertIn('自动生成 | 1', report)

    def test_ingredient_only_is_pending_and_never_written_as_empty_coverage(self):
        self.build_package([self.record(name='乙药注射液', ingredient='甲药')])
        self.names.write_text('甲药注射液\n', encoding='utf-8')
        rows, report = self.generate()
        self.assertEqual(rows, [])
        self.assertIn('仅成分一致 | 1', report)
        self.assertIn('甲药注射液', report)

    def test_exact_match_precedes_salt_stripping_and_used_suffix_is_reported(self):
        self.build_package([self.record(english='Component A hydrochloride')])
        rows, report = self.generate()
        self.assertEqual(json.loads(rows[0]['ingredients_en']), ['Component A'])
        self.assertIn('hydrochloride', report)
        self.assertIn('Component A hydrochloride → Component A', report)
        data = json.loads(self.snapshot.read_text())
        data['drugs'].append(dict(id='3', name='Component A hydrochloride'))
        self.snapshot.write_text(json.dumps(data), encoding='utf-8')
        rows, report = self.generate()
        self.assertEqual(json.loads(rows[0]['ingredients_en']), ['Component A hydrochloride'])
        self.assertIn('使用的盐名后缀：无', report)

    def test_manual_priority_preserves_all_rows_and_reports_difference(self):
        self.build_package()
        manual = [dict(zh_name='甲药片', ingredients_en='["Component B"]',
                       confirmed_by='人工甲', note='原始依据'),
                  dict(zh_name='乙药注射液', ingredients_en='[]', confirmed_by='人工甲', note='已确认无覆盖')]
        self.write_csv(self.manual, manual, list(manual[0]))
        rows, report = self.generate()
        self.assertEqual(rows, manual)
        self.assertIn('手工与自动不同', report)
        self.assertIn('Component A', report)
        self.assertIn('Component B', report)
        self.assertIn('手工优先 | 1', report)

    def test_missing_label_missing_english_and_unknown_ddinter_are_classified(self):
        self.build_package([self.record(english=None),
                            self.record('2', '乙药注射液', 'Unknown component', '乙药')])
        self.names.write_text('甲药片\n乙药注射液\n未收录药片\n', encoding='utf-8')
        rows, report = self.generate()
        self.assertEqual(rows, [])
        for reason in ['无说明书', '成分无英文名', 'DDInter 无此成分']:
            self.assertIn(reason + ' | 1', report)
        for name in ['甲药片', '乙药注射液', '未收录药片']:
            self.assertIn(name, report)

    def test_manual_priority_does_not_hide_missing_english_in_attempt_counts(self):
        self.build_package([self.record(english=None)])
        self.write_csv(self.manual, [dict(zh_name='甲药片', ingredients_en='["Component A"]',
                                        confirmed_by='人工甲', note='已确认')],
                       ['zh_name', 'ingredients_en', 'confirmed_by', 'note'])
        rows, report = self.generate()
        self.assertEqual(rows[0]['confirmed_by'], '人工甲')
        self.assertIn('自动尝试：成分无英文名 | 1', report)

    def test_compound_requires_all_ingredients_and_deduplicates_targets(self):
        record = self.record()
        record['分类路径'].append({'成分ID': 'second', '成分名称': '乙药', '英文名称': None})
        self.build_package([record])
        rows, report = self.generate()
        self.assertEqual(rows, [])
        self.assertIn('成分无英文名 | 1', report)

    def test_compound_success_and_output_is_consumable_by_existing_builder(self):
        record = self.record()
        record['分类路径'] += [dict(成分ID='second', 成分名称='乙药', 英文名称='component b'),
                             dict(成分ID='third', 成分名称='甲药盐', 英文名称='Component A sodium')]
        self.build_package([record])
        rows, _ = self.generate()
        self.assertEqual(json.loads(rows[0]['ingredients_en']), ['Component A', 'Component B'])
        build_ddi(self.snapshot, self.out, self.root / 'ddi-package')
        with sqlite3.connect(self.root / 'ddi-package' / 'ddi.sqlite') as conn:
            self.assertEqual(json.loads(conn.execute('SELECT ingredients_json FROM zh_map').fetchone()[0]),
                             ['Component A', 'Component B'])

    def test_no_ingredient_records_is_missing_english(self):
        record = self.record()
        record['主表']['英文名称'] = 'Component A'
        record['分类路径'] = []
        self.build_package([record])
        rows, report = self.generate()
        self.assertEqual(rows, [])
        self.assertIn('成分无英文名 | 1', report)

    def test_unknown_component_prevents_partial_compound_mapping(self):
        record = self.record()
        record['分类路径'].append(dict(成分ID='second', 成分名称='乙药', 英文名称='Unknown component'))
        self.build_package([record])
        rows, report = self.generate()
        self.assertEqual(rows, [])
        self.assertIn('DDInter 无此成分 | 1', report)
        self.assertIn('Unknown component', report)

    def test_salt_removal_is_suffix_only_and_does_not_guess_other_variants(self):
        self.build_package([self.record(english='Hydrochloride Component A')])
        rows, report = self.generate()
        self.assertEqual(rows, [])
        self.assertIn('DDInter 无此成分 | 1', report)

    def test_csv_name_alias_and_two_drugs(self):
        self.build_package([self.record(), self.record('2', '乙药注射液', 'Component B', '乙药')])
        self.names = self.root / 'names.csv'
        self.write_csv(self.names, [dict(name='甲药片'), dict(name='乙药注射液')], ['name'])
        rows, report = self.generate()
        self.assertEqual([row['zh_name'] for row in rows], ['甲药片', '乙药注射液'])
        self.assertIn('自动生成 | 2', report)

    def test_conflicting_same_name_identity_is_rejected(self):
        self.build_package()
        self.names = self.root / 'names.csv'
        self.write_csv(self.names, [dict(zh_name='甲药片', specification='10mg'),
                                   dict(zh_name='甲药片', specification='20mg')],
                       ['zh_name', 'specification'])
        with self.assertRaisesRegex(ValueError, 'names_conflicting_identity'):
            self.generate()
        self.assertFalse(self.out.exists())

    def test_output_cannot_overwrite_inputs(self):
        self.build_package()
        original = self.manual.read_bytes()
        self.out = self.manual
        with self.assertRaisesRegex(ValueError, 'output_overlaps_input'):
            self.generate()
        self.assertEqual(self.manual.read_bytes(), original)

    def test_ambiguous_ddinter_capitalization_is_rejected(self):
        self.build_package()
        data = json.loads(self.snapshot.read_text())
        data['drugs'].append(dict(id='3', name='COMPONENT A'))
        self.snapshot.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'ddi_name_case_ambiguous'):
            self.generate()
        self.assertFalse(self.out.exists())

    def test_duplicate_names_are_processed_once_and_bom_is_supported(self):
        self.build_package()
        self.names.write_text('\ufeff甲药片\n\n甲药片\n', encoding='utf-8')
        rows, report = self.generate()
        self.assertEqual(len(rows), 1)
        self.assertIn('去重药名 | 1', report)

    def test_bad_manual_rows_fail_before_writing_outputs(self):
        self.build_package()
        for values in [('[]', ''), ('["Unknown"]', '人工甲'), ('null', '人工甲')]:
            with self.subTest(values=values):
                self.write_csv(self.manual, [dict(zh_name='甲药片', ingredients_en=values[0],
                                                confirmed_by=values[1], note='')],
                               ['zh_name', 'ingredients_en', 'confirmed_by', 'note'])
                with self.assertRaises(ValueError):
                    self.generate()
                self.assertFalse(self.out.exists())
                self.assertFalse(self.report.exists())

    def test_tampered_package_is_rejected(self):
        self.build_package()
        database = self.package / 'labels.sqlite'
        database.write_bytes(database.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, 'label_package_hash_mismatch'):
            self.generate()
        self.assertFalse(self.out.exists())

    def test_cli_from_outside_repository(self):
        self.build_package()
        script = Path(__file__).resolve().parents[3] / 'scripts/ddi/build_zh_map_from_labels.py'
        result = subprocess.run([sys.executable, str(script), '--names', str(self.names),
                                 '--label-package', str(self.package), '--ddi-snapshot', str(self.snapshot),
                                 '--manual-map', str(self.manual), '--out', str(self.out),
                                 '--report', str(self.report)], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.report.is_file())
        self.assertIn('甲药片', self.out.read_text(encoding='utf-8-sig'))


if __name__ == '__main__':
    unittest.main()
