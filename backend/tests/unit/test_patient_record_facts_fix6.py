"""Horizontal cells: real OCR boundaries and deterministic, model-free copying."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from collections import Counter
from app.services import patient_record_facts as f
from tests.support.patient_record_eval_fixture import load
from tests.unit.test_patient_record_facts import snapshot, unit


def forbidden(*args):
    raise AssertionError('horizontal tables must not request a model')


def tables(sample, page):
    snap = load(sample, [page])
    snap['units'] = [u for u in snap['units'] if u['unit_type'] == 'table']
    return snap


def run(snap):
    work = f.build_work(snap)
    results = [f.advance(w, {}, 'offline', {}, forbidden) for w in work]
    return work, results, [x for r in results for x in r['facts']]


def measured_table():
    # Contract fixture, deliberately separate from the unmodified real OCR.
    html = '<table><tr><td>日期</td><td colspan="6">2024-01-09</td><td colspan="6">10</td></tr>'
    html += '<tr><td>时间</td>' + '<td>3</td><td>7</td><td>11</td><td>15</td><td>19</td><td>23</td>' * 2 + '</tr>'
    html += '<tr><td>呼吸(次/分)</td><td>18</td><td colspan="2">20 21</td>' + '<td></td>' * 9 + '</tr>'
    for name, first, second in [('血压(mmHg)', '120/80', '110/70'), ('入量(ml)', '1000', '1200'),
                                 ('出量(ml)', '900', '1100'), ('大便次数', '0', '1'), ('体重(Kg)', '卧床', '死亡')]:
        html += f'<tr><td>{name}</td><td colspan="6">{first}</td><td colspan="6">{second}</td></tr>'
    html += '</table>'
    u = unit(); u.update(unit_type='table', table_ref={'raw_structure': {'html': html}})
    return snapshot([u])


class Fix6Tests(unittest.TestCase):
    def check_results(self, work, results):
        self.assertTrue(all(r['status'] == 'complete' for r in results), results)
        coverage = f.coverage(work, results)
        self.assertEqual(coverage['total'], coverage['accounted'])
        self.assertEqual(coverage['uncovered'], 0)
        for w, r in zip(work, results):
            atoms = {a['atom_id']: a for a in w['atoms']}
            for fact in r['facts']:
                self.assertEqual(fact, f.revalidate_stored_fact(fact, atoms))
                self.assertEqual(fact['fields']['value'], atoms[fact['atom_id']]['text'])

    def test_real_s1_cells_and_ambiguous_alignment(self):
        work, results, facts = run(tables('s1', 35))
        self.check_results(work, results)
        self.assertEqual(Counter(x['fields']['name'] for x in facts), {'大便次数': 5, '血压': 1, '体重': 1, '身高': 1})
        bp = next(x for x in facts if x['fields']['name'] == '血压')
        self.assertEqual(bp['fields']['value'], '89/59 91/50')
        self.assertEqual(bp['quality'], 'needs_review')
        # Actual OCR dates start at column 2, hours/body at column 3.
        # Do not silently repair that off-by-one using the image.
        self.assertTrue(all('time' not in x['fields'] for x in facts))

    def test_real_s3_ocr_is_truncated_not_58_invented_values(self):
        snap = tables('s3', 55)
        self.assertFalse(any('呼吸' in u['full_text'] for u in snap['units']))
        work, results, facts = run(snap)
        self.check_results(work, results)
        self.assertEqual(facts, [])
        self.assertTrue(all(o['status'] == 'no_fact' for r in results for o in r['outcomes']))

    def test_cells_daily_spans_multivalue_and_non_numeric(self):
        snap = measured_table()
        work, results, facts = run(snap)
        self.check_results(work, results)
        self.assertEqual(Counter(x['fields']['name'] for x in facts), {'呼吸': 2, '血压': 2, '入量': 2, '出量': 2, '大便次数': 2})
        breaths = [x for x in facts if x['fields']['name'] == '呼吸']
        self.assertEqual(breaths[0]['fields'], {'name': '呼吸', 'unit': '次/分', 'value': '18', 'time': '2024-01-09 3'})
        self.assertEqual(breaths[1]['fields']['value'], '20 21')
        self.assertEqual(breaths[1]['quality'], 'needs_review')
        self.assertNotIn('time', breaths[1]['fields'])
        self.assertEqual([x['fields']['time'] for x in facts if x['fields']['name'] == '入量'], ['2024-01-09', '10'])
        self.assertEqual(sum(len(w['atoms']) for w in work), sum(len(r) for r in f.rows_for(snap['units'][0])))
        no_fact = {a['atom_id'] for w in work for a in w['atoms'] if a['text'] in ('卧床', '死亡', '')}
        self.assertTrue(all(o['status'] == 'no_fact' for r in results for o in r['outcomes'] if o['atom_id'] in no_fact))

    def test_rowspan_reservation_equal_values_and_ambiguous_single_cell(self):
        snap = measured_table()
        html = snap['units'][0]['table_ref']['raw_structure']['html']
        html = html.replace('<td>18</td>', '<td>18 19</td>')
        html = html.replace('<td>入量(ml)</td><td colspan="6">1000</td><td colspan="6">1200</td>',
                            '<td rowspan="2">出量</td><td colspan="6">1000</td><td colspan="6">1000</td>')
        html = html.replace('<td>出量(ml)</td>', '')
        snap['units'][0]['table_ref']['raw_structure']['html'] = html
        work, results, facts = run(snap)
        self.check_results(work, results)
        breath = next(x for x in facts if x['fields']['value'] == '18 19')
        self.assertNotIn('time', breath['fields'])
        equal = [x for x in facts if x['fields']['value'] == '1000']
        self.assertEqual(len({x['fact_id'] for x in equal}), 2)

    def test_does_not_recognize_arbitrary_numeric_header(self):
        from app.services.patient_record_fact_horizontal import cells
        snap = measured_table()
        rows = f.rows_for(snap['units'][0])
        rows[1][1]['text'] = '99'
        self.assertIsNone(cells(rows))

    def test_publication_rejects_changed_cell_time_name_and_unit(self):
        work, results, facts = run(measured_table())
        self.assertTrue(facts)
        atoms = {a['atom_id']: a for w in work for a in w['atoms']}
        for key, value in [('value', '20'), ('time', '2024-01-10 3'), ('name', '血压'), ('unit', 'ml')]:
            fact = copy.deepcopy(facts[0]); fact['fields'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                f.revalidate_stored_fact(fact, atoms)


if __name__ == '__main__':
    unittest.main()
