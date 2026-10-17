"""Shared interaction-package lookup used by tools and the checker."""
import csv
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.services import ddi_library
from scripts.ddi.build_ddi_package import build


class PairStatusTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = {'drugs': [dict(id=i, name=name, atc=[]) for i, name in enumerate(('x', 'y', 'z'), 1)],
                'interactions': [[1, 2, 'Major', 'm1']],
                'mechanisms': {'m1': dict(text='说明一')}}
        (self.root / 'source.json').write_text(json.dumps(data), encoding='utf-8')
        with (self.root / 'map.csv').open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['zh_name', 'ingredients_en', 'confirmed_by', 'note'])
            for name, ingredients in (('合成甲', ['x']), ('合成乙', ['y']), ('合成丙', ['z']), ('合成空', [])):
                writer.writerow([name, json.dumps(ingredients), '确认者', ''])
        self.package = self.root / 'package'
        build(self.root / 'source.json', self.root / 'map.csv', self.package)

    def status(self, names, path):
        with patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': str(path)}):
            return ddi_library.pair_status(names)

    def test_every_pair_with_package_version(self):
        out = self.status(['合成甲', '合成乙', '合成丙'], self.package)
        self.assertEqual(out['package']['package_version'], 'ddinter2-openmrs-20261015+map1')
        self.assertEqual(out['reason_codes'], [])
        by_pair = {(p['a'], p['b']): p for p in out['pairs']}
        self.assertEqual(len(by_pair), 3)
        hit = by_pair[('合成甲', '合成乙')]
        self.assertEqual((hit['status'], hit['level'], hit['mechanism']), ('hit', 'Major', '说明一'))
        self.assertEqual(by_pair[('合成甲', '合成丙')]['status'], 'not_listed')

    def test_unavailable_package_is_reported_not_silent(self):
        out = self.status(['合成甲', '合成乙'], self.root / 'missing')
        self.assertIsNone(out['package'])
        self.assertEqual(out['reason_codes'], ['ddi_package_unavailable'])
        self.assertEqual({p['status'] for p in out['pairs']}, {'db_unavailable'})
        self.assertIn('不可用', out['pairs'][0]['note'])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(ddi_library.pair_status(['合成甲', '合成乙'])['reason_codes'],
                             ['ddi_package_not_installed'])

    def test_hash_mismatch_is_named(self):
        (self.package / 'zh-map.csv').write_text('changed', encoding='utf-8')
        out = self.status(['合成甲', '合成乙'], self.package)
        self.assertEqual(out['reason_codes'], ['ddi_package_hash_mismatch'])
        self.assertEqual(out['pairs'][0]['status'], 'db_unavailable')

    def test_unmapped_or_uncovered_name_is_not_counted_as_no_interaction(self):
        out = self.status(['合成甲', '库里没有的名字', '合成空'], self.package)
        statuses = {(p['a'], p['b']): p['status'] for p in out['pairs']}
        self.assertEqual(statuses[('合成甲', '库里没有的名字')], 'unmapped')
        self.assertEqual(statuses[('合成甲', '合成空')], 'out_of_library')
        self.assertTrue(all('未能核对' in p['note'] for p in out['pairs']))

    def test_blank_and_repeated_names_are_dropped(self):
        out = self.status(['合成甲', ' ', '合成甲', '合成乙'], self.package)
        self.assertEqual([(p['a'], p['b']) for p in out['pairs']], [('合成甲', '合成乙')])


if __name__ == '__main__':
    unittest.main()
