"""M3.1 fix2: offline M2 replay for blank pages and generic title types."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from dataclasses import asdict
from pathlib import Path

from app.services import patient_record_structure as structure
from app.services import patient_record_processing as processing
from app.services import patient_record_pages as pages
from tests.unit.test_patient_record_structure_fix1 import strong_signal_double
from tests.unit.test_patient_record_structure import unit


from tests.support.real_recording import REAL_EVIDENCE, require_real_recording


def replay_pages():
    payload = json.loads(require_real_recording(REAL_EVIDENCE / 'm2a-real/s3.json').read_text())
    result = []
    for item in payload['pages']:
        page = pages.PageResult(**{
            **item,
            'geometry': pages.Geometry(**item['geometry']),
            'blocks': [pages.Block(**value) for value in item['blocks']],
            'tables': [pages.Table(**value) for value in item['tables']],
            'image_regions': [pages.Region(**value) for value in item['image_regions']],
            'unrecognized_regions': [pages.Region(**value) for value in item['unrecognized_regions']],
            'quality_signals': [pages.QualitySignal(**value) for value in item['quality_signals']],
        })
        result.append((asdict(page), processing.content_units(page)))
    return result


class BlankPageAndFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = replay_pages()
        cls.units, cls.roles = structure.reading_input(cls.source)
        cls.state = structure.initial_state(cls.units, cls.roles)
        while not cls.state.get('complete'):
            cls.state = structure.advance(cls.state, cls.units, 'offline', {}, strong_signal_double)

    def test_watermark_only_pages_are_unassigned_and_accounted(self):
        self.assertFalse(any(u['page_no'] in {21, 24} for u in self.units))
        for page_no in (21, 24):
            raw = self.source[page_no - 1][1]
            self.assertTrue(raw)
            self.assertTrue(all(self.roles[u['unit_id']]['role'] == 'blank_page' for u in raw))
        self.assertEqual(self.state['coverage']['raw_units_accounted'], sum(len(raw) for _, raw in self.source))
        self.assertFalse(any(n['start_page'] <= page_no <= n['end_page']
                             for n in self.state['nodes'] for page_no in (21, 24)))

    def test_ct_and_ecg_have_distinct_ranges_without_extra_fragmentation(self):
        first_22 = next(u for u in self.units if u['page_no'] == 22)
        self.assertIn('form_change', structure.signals(self.units, self.units.index(first_22)))
        self.assertIn(first_22['unit_id'],
                      [self.units[i]['unit_id'] for job in structure.initial_state(self.units, self.roles)['jobs']
                       for i in job['targets']])
        containing_20 = [n for n in self.state['nodes'] if n['start_page'] <= 20 <= n['end_page']]
        containing_22 = [n for n in self.state['nodes'] if n['start_page'] <= 22 <= n['end_page']]
        self.assertEqual(len(containing_20), 1)
        self.assertEqual(len(containing_22), 1)
        self.assertIsNot(containing_20[0], containing_22[0])
        self.assertEqual((containing_20[0]['start_page'], containing_20[0]['end_page']), (20, 20))
        self.assertEqual((containing_22[0]['start_page'], containing_22[0]['end_page']), (22, 23))
        self.assertEqual([n for n in self.state['nodes'] if n['start_page'] <= 23 <= n['end_page']],
                         containing_22)
        self.assertLessEqual(len(self.state['audits']), 40)


class GenericTypeTests(unittest.TestCase):
    def test_generic_titles(self):
        examples = {
            '营养风险筛查表': '评估量表', '疼痛评分': '评估量表', '跌倒风险评估表': '评估量表',
            '手术安全核查表': '核查表', '授权委托书': '委托书',
            '麻醉小结': '麻醉小结', '入院证': '证明', '住院证明书': '证明',
        }
        for title, expected in examples.items():
            with self.subTest(title=title):
                self.assertEqual(structure.rule_type([unit(0, title)]), expected)
                self.assertIn(expected, structure.TYPES)

    def test_mentions_in_narrative_are_not_titles(self):
        for title in ('患者需签署授权委托书', '请填写疼痛评分表', '本人已收到入院证'):
            with self.subTest(title=title):
                self.assertIsNone(structure.rule_type([unit(0, title)]))
