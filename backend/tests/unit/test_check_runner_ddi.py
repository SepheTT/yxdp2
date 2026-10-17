"""Synthetic package construction and pair accounting."""
import csv
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.services import ddi_library
from app.services.check_runner import ddi, tools
from app.services.check_runner.model import CheckItem, Group, PAIR_STATUS, Unit
from scripts.ddi.build_ddi_package import build


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.kb = self.root / 'source.json'
        self.mapping = self.root / 'map.csv'
        self.out = self.root / 'package'
        self.data = {
            'drugs': [dict(id=i, name=name, rxcui=str(i), atc=['A'])
                      for i, name in enumerate(('x', 'y', 'z', 'w'), 1)],
            'interactions': [[3, 2, 'Major', 'm1'], [1, 4, 'Minor', 'm2'],
                             [2, 4, 'Moderate', 'm3'], [3, 4, 'Unknown', 'absent']],
            'mechanisms': {'m1': dict(text='说明一', categories=[]),
                           'm2': dict(text='说明二', categories=[]),
                           'm3': dict(text='说明三', categories=[])},
            'derived_interactions': [[1, 2, 'Major', 'm1']],
            'disease_items': ['忽略'], 'ciel': {'ignored': True},
        }
        self.rows = [('名称甲', ['x']), ('名称乙', ['y']), ('名称丙', ['z']),
                     ('名称丁', ['w']), ('别名甲', ['x']), ('名称空', []),
                     ('组合甲', ['x', 'y']), ('组合乙', ['x', 'z'])]
        self.write_inputs()
        self.check = CheckItem('check_1', '检查一', '核对条目', 's1',
                               tools=('drug_interaction_db',))
        self.scope = {'mode': 'group', 'unit_ids': []}

    def write_inputs(self, confirmed_by='确认者'):
        self.kb.write_text(json.dumps(self.data, ensure_ascii=False), encoding='utf-8')
        with self.mapping.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['zh_name', 'ingredients_en', 'confirmed_by', 'note'])
            for name, ingredients in self.rows:
                writer.writerow([name, json.dumps(ingredients), confirmed_by, ''])

    def package(self):
        build(self.kb, self.mapping, self.out)
        package = ddi_library.load(self.out)
        self.addCleanup(package.close)
        return package

    def units(self, *names):
        return [Unit(f'u{i}', 'g1', f'条目{i}', {'自定列': name}, {})
                for i, name in enumerate(names, 1)]

    def records(self, names, package, **kwargs):
        units = self.units(*names)
        group = Group('g1', '组1', tuple(unit.unit_id for unit in units))
        return ddi.pair_records(group, units, self.check, self.scope, package,
                                name_of=lambda unit: unit.fields.get('自定列'), **kwargs)

    def test_build_manifest_hashes_and_only_declared_tables(self):
        package = self.package()
        manifest = json.loads((self.out / 'manifest.json').read_text())
        for key, path in [('source_sha256', self.kb),
                          ('sqlite_sha256', self.out / 'ddi.sqlite'),
                          ('zh_map_sha256', self.out / 'zh-map.csv')]:
            self.assertEqual(manifest[key], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual((self.out / 'zh-map.csv').read_bytes(), self.mapping.read_bytes())
        self.assertEqual(manifest['data_license'], 'CC BY-NC-SA 4.0')
        self.assertEqual(manifest['packaging_license'], 'MPL 2.0')
        self.assertEqual(manifest['citation'], 'Xiong G, et al. NAR 2025;53(D1):D1356-D1364')
        self.assertTrue(manifest['built_at'])
        self.assertEqual(package.version, 'ddinter2-openmrs-20261015+map1')
        for value in (manifest['source'], manifest['data_license'], package.version):
            self.assertIn(value, package.source_label)
        with sqlite3.connect(self.out / 'ddi.sqlite') as conn:
            self.assertEqual({row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}, {'drugs', 'pairs', 'zh_map'})
            self.assertEqual(conn.execute('SELECT a,b FROM pairs ORDER BY a,b').fetchall(),
                             [('1', '4'), ('2', '3'), ('2', '4'), ('3', '4')])
            self.assertEqual(conn.execute('SELECT mechanism FROM pairs WHERE a=? AND b=?',
                                          ('3', '4')).fetchone(), (None,))

    def test_cli_builds_package(self):
        script = Path(__file__).resolve().parents[3] / 'scripts/ddi/build_ddi_package.py'
        result = subprocess.run([sys.executable, str(script), '--kb-json', str(self.kb),
                                 '--zh-map', str(self.mapping), '--out', str(self.out)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        package = ddi_library.load(self.out)
        self.addCleanup(package.close)
        self.assertEqual(package.ingredients('名称甲'), ['x'])

    def test_builder_skips_self_pairs_and_records_count(self):
        self.data['interactions'].append([2, 2, 'Major', 'm1'])
        self.write_inputs()
        build(self.kb, self.mapping, self.out)
        manifest = json.loads((self.out / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['skipped_self_pairs'], 1)
        self.assertIsNotNone(ddi_library.load(self.out))

    def test_builder_requires_confirmation(self):
        self.write_inputs(confirmed_by='  ')
        with self.assertRaisesRegex(ValueError, 'ddi_map_unconfirmed'):
            build(self.kb, self.mapping, self.out)

    def test_builder_rejects_unknown_ingredient_instead_of_false_not_listed(self):
        self.rows.append(('名称戊', ['missing']))
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, 'ddi_map_ingredient_unknown'):
            build(self.kb, self.mapping, self.out)

    def test_builder_requires_explicit_array_mapping(self):
        self.rows.append(('名称戊', 'x'))
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, 'ddi_map_invalid'):
            build(self.kb, self.mapping, self.out)

    def test_ingredients_exact_then_form_fallback_and_alias(self):
        self.rows.append(('名称甲片', ['y']))
        self.write_inputs()
        package = self.package()
        self.assertEqual(package.ingredients('名称甲片'), ['y'])
        self.assertEqual(package.ingredients('名称乙片'), ['y'])
        self.assertEqual(package.ingredients('别名甲'), ['x'])
        self.assertEqual(package.ingredients('组合甲'), ['x', 'y'])
        self.assertEqual(package.ingredients('名称空'), [])
        self.assertIsNone(package.ingredients('未知名称'))

    def test_hash_mismatch_for_either_file(self):
        self.package()
        for filename in ('ddi.sqlite', 'zh-map.csv'):
            with self.subTest(filename=filename):
                path = self.out / filename
                original = path.read_bytes()
                path.write_bytes(original + b'changed')
                try:
                    with self.assertRaisesRegex(ValueError, '^ddi_package_hash_mismatch$'):
                        ddi_library.load(self.out)
                finally:
                    path.write_bytes(original)

    def test_read_only_connection_rejects_writes(self):
        package = self.package()
        with self.assertRaises(sqlite3.OperationalError):
            package.conn.execute('DELETE FROM pairs')

    def test_load_uses_environment_or_returns_none(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(ddi_library.load())
        self.package()
        with patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': str(self.out)}):
            package = ddi_library.load()
            self.addCleanup(package.close)
            self.assertEqual(package.ingredients('名称甲'), ['x'])

    def test_all_eight_statuses_and_priority(self):
        package = self.package()
        cases = [('db_unavailable', ['', '未知名称'], None, False),
                 ('insufficient', ['', '未知名称'], package, False),
                 ('unmapped', ['未知名称', '名称空'], package, False),
                 ('out_of_library', ['名称空', '名称甲'], package, False),
                 ('not_concurrent', ['名称乙', '名称丙'], package, False),
                 ('hit', ['名称乙', '名称丙'], package, True),
                 ('same_ingredient', ['名称甲', '别名甲'], package, True),
                 ('not_listed', ['名称甲', '名称乙'], package, True)]
        self.assertEqual({case[0] for case in cases}, set(PAIR_STATUS))
        for status, names, installed, concurrent in cases:
            with self.subTest(status=status):
                record, = self.records(names, installed, concurrent=lambda a, b: concurrent)
                self.assertEqual(record.status, status)
                self.assertEqual((record.group_id, record.check_id, record.unit_a, record.unit_b),
                                 ('g1', 'check_1', 'u1', 'u2'))
                if installed:
                    self.assertEqual(record.source, installed.source_label)

    def test_compounds_keep_shared_ingredient_and_other_hit(self):
        record, = self.records(['组合甲', '组合乙'], self.package())
        self.assertEqual((record.status, record.level, record.mechanism, record.shared_ingredients),
                         ('hit', 'Major', '说明一', ('x',)))

    def test_compounds_select_most_severe_with_matching_mechanism(self):
        record, = self.records(['组合甲', '名称丁'], self.package())
        self.assertEqual((record.status, record.level, record.mechanism),
                         ('hit', 'Moderate', '说明三'))

    def test_shared_ingredient_without_hit_is_not_not_listed(self):
        record, = self.records(['组合甲', '名称甲'], self.package())
        self.assertEqual((record.status, record.shared_ingredients), ('same_ingredient', ('x',)))

    def test_alias_hit_and_symmetric_lookup(self):
        record, = self.records(['名称丁', '别名甲'], self.package())
        self.assertEqual((record.status, record.level), ('hit', 'Minor'))

    def test_unknown_level_and_absent_mechanism_are_preserved(self):
        record, = self.records(['名称丁', '名称丙'], self.package())
        self.assertEqual((record.status, record.level, record.mechanism), ('hit', 'Unknown', None))

    def test_group_all_pairs_without_requires_filter(self):
        self.scope = {'mode': 'group', 'unit_ids': ['u1'], 'requires': 's2'}
        records = self.records(['名称甲', '名称乙', '名称丙', '名称丁'], self.package())
        self.assertEqual([(r.unit_a, r.unit_b) for r in records],
                         [('u1', 'u2'), ('u1', 'u3'), ('u1', 'u4'),
                          ('u2', 'u3'), ('u2', 'u4'), ('u3', 'u4')])
        self.assertEqual(len({r.pair_id for r in records}), 6)

    def test_each_one_target_four_units_yields_three_pairs(self):
        self.scope = {'mode': 'each', 'unit_ids': ['u2']}
        records = self.records(['名称甲', '名称乙', '名称丙', '名称丁'], self.package())
        self.assertEqual([(r.unit_a, r.unit_b) for r in records],
                         [('u1', 'u2'), ('u2', 'u3'), ('u2', 'u4')])

    def test_each_multiple_targets_deduplicates_and_empty_targets_yield_none(self):
        package = self.package()
        self.scope = {'mode': 'each', 'unit_ids': ['u1', 'u2']}
        records = self.records(['名称甲', '名称乙', '名称丙', '名称丁'], package)
        self.assertEqual(len(records), 5)
        self.assertEqual(len({r.pair_id for r in records}), 5)
        self.scope['unit_ids'] = []
        self.assertEqual(self.records(['名称甲', '名称乙'], package), [])

    def test_only_group_members_are_used_and_single_member_yields_none(self):
        package = self.package()
        units = self.units('名称甲', '名称乙', '名称丙')
        group = Group('g1', '组1', ('u1', 'u3'))
        records = ddi.pair_records(group, units, self.check, self.scope, package,
                                   name_of=lambda unit: unit.fields['自定列'])
        self.assertEqual([(r.unit_a, r.unit_b) for r in records], [('u1', 'u3')])
        self.assertEqual(self.records(['名称甲'], package), [])

    def test_missing_name_binding_is_insufficient(self):
        package = self.package()
        units = self.units('名称甲', '名称乙')
        group = Group('g1', '组1', ('u1', 'u2'))
        records = ddi.pair_records(group, units, self.check, self.scope, package, name_of=None)
        self.assertEqual(records[0].status, 'insufficient')
        for empty in (None, '', '  '):
            with self.subTest(empty=empty):
                self.assertEqual(self.records([empty, '名称甲'], package)[0].status, 'insufficient')

    def test_pair_ids_are_stable_and_distinct_across_checks_and_groups(self):
        package = self.package()
        first, = self.records(['名称甲', '名称乙'], package)
        again, = self.records(['名称甲', '名称乙'], package)
        self.assertEqual(first.pair_id, again.pair_id)
        self.check = CheckItem('check_2', '检查二', '核对条目', 's1')
        other, = self.records(['名称甲', '名称乙'], package)
        self.assertNotEqual(first.pair_id, other.pair_id)
        units = [Unit('u1', 'g2', '', {'自定列': '名称甲'}, {}),
                 Unit('u2', 'g2', '', {'自定列': '名称乙'}, {})]
        record, = ddi.pair_records(Group('g2', '组2', ('u1', 'u2')), units, self.check,
                                   self.scope, package, name_of=lambda u: u.fields['自定列'])
        self.assertNotEqual(other.pair_id, record.pair_id)

    def test_registry_contract(self):
        self.assertEqual(tools.names(), ('drug_label', 'drug_interaction_db'))
        spec = tools.get('drug_interaction_db')
        self.assertEqual(spec.inputs, (('name', '名称', True),))
        self.assertEqual(spec.default_options, {})
        self.assertIn('已查未收录不代表没有问题', tools.PAIR_NOTICE[spec.name])


if __name__ == '__main__':
    unittest.main()
