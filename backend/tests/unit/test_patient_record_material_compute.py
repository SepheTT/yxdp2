from tests.support import test_env  # noqa: F401
import unittest
from app.services.material_blocks.compute import add_computations
from app.services import patient_record_result_contract as gate


def med(entry, name, dose, unit, freq, start, stop):
    return dict(entry_id=entry, name=name, dose=dose, unit=unit, frequency=freq, start_time=start, stop_time=stop)


def materials(weight='29 kg'):
    meds = dict(block_id='record.medications', items=[
        med('a', '注射用头孢噻肟钠（国采）', '1.5', 'g', 'st', '2026-02-25 14:13', '2026-02-25 14:13'),
        med('b', '注射用头孢噻肟钠（国采）', '1.5', 'g', 'bid', '2026-02-26 09:00', '2026-02-28 08:28'),
        med('c', '0.9%氯化钠注射液', '100', 'ml', 'bid', '2026-02-26 09:00', None)])
    basics = dict(block_id='record.basics', items=[dict(fact_id='basics_1', fields={'name': '体重', 'value': weight})])
    return [meds, basics]


class Computations(unittest.TestCase):
    def test_durations_same_drug_span_and_per_kg_doses(self):
        m = materials(); texts = add_computations(m)
        a, b, c = m[0]['items']
        self.assertEqual(b['computed']['duration'], '本条医嘱 47.5 小时（约 2.0 天）')
        # The L7 case: first dose before surgery to the last stop is 66 hours, not 42.
        self.assertEqual(b['computed']['same_drug_span'], '同名药首次开始至最后停止 66.2 小时（约 2.8 天）')
        self.assertEqual(b['computed']['dose_per_kg'], '单次 51.72 mg/kg（体重 29 kg）')
        self.assertEqual(b['computed']['daily_per_kg'], '每日 103.45 mg/kg')
        self.assertNotIn('daily_per_kg', a['computed'])           # 'st' has no daily count
        self.assertNotIn('computed', c)                           # volume units are not mass doses
        self.assertIn('computed_note', m[0]); self.assertIn('每日 103.45 mg/kg', texts)

    def test_no_weight_means_no_per_kg_and_nothing_is_invented(self):
        m = materials(weight='未测'); add_computations(m)
        self.assertNotIn('dose_per_kg', m[0]['items'][1]['computed'])
        self.assertEqual(add_computations([dict(block_id='record.basics', items=[])]), [])


class ProseCheck(unittest.TestCase):
    def check(self, prose, excerpt, computed=()):
        fact = {'fact_id': 'f1', 'raw_fields': {}, 'record_refs': [{'excerpt': excerpt}]}
        matcher, names = gate._drug_matcher([fact])
        issue = {k: '' for k in gate.ISSUE_FIELDS}; issue['reasoning'] = prose
        return gate._check_prose(issue, [fact], [], matcher, names, computed=computed)[1]

    def test_host_computed_values_are_matched_and_wrong_ones_flagged(self):
        computed = ['同名药首次开始至最后停止 66.2 小时（约 2.8 天）']
        self.assertEqual(self.check('总时长 66.2 小时', '2026-02-28 08:28', computed), [])
        self.assertEqual([m['text'] for m in self.check('总时长约 42 小时', '2026-02-28 08:28', computed)], ['42 小时'])

    def test_grades_are_checked_against_the_record(self):
        excerpt = '左颌下淋巴结切除活检术 二级 限期 Ⅱ / 甲 全身麻醉'
        self.assertEqual([m['text'] for m in self.check('该手术为Ⅰ类切口', excerpt)], ['Ⅰ类'])
        self.assertEqual(self.check('切口为Ⅱ类，愈合甲级', excerpt), [])
