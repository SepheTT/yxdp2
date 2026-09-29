"""Offline regressions against M4 transcript pages; no model or database calls."""
# Frozen single-call fixtures test the unchanged gate; fix8 tests grouped orchestration.
from tests.support import test_env  # noqa: F401
import unittest

from app.services import patient_record_facts as f
from tests.support.patient_record_eval_fixture import load
from tests.unit.test_patient_record_facts import META, snapshot


def source_unit(page, needle):
    return next(u for u in load('s2', [page])['units'] if needle in u['full_text'])


def extract(unit, candidates):
    work = f.build_work(snapshot([unit]))[0]
    def reply(task, context, *args):
        return {'facts': [{'ref': 'u1', **item} for item in candidates],
                'no_fact': [], 'needs_review': [], 'failed': []}, META
    return work, f.advance(work, {}, 'v', {}, reply,_task=f.FACT_EXTRACT_TASK)


class Fix5Tests(unittest.TestCase):
    def test_real_vitals_and_lab_split_with_normalization(self):
        vitals = source_unit(5, '37.2℃')
        work, result = extract(vitals, [
            {'dimension': 'vital_sign', 'fields': {'name': 'T', 'value': '37.2℃'}},
            {'dimension': 'vital_sign', 'fields': {'name': 'BP', 'value': '87/59mmHg'}},
            {'dimension': 'vital_sign', 'fields': {'name': 'R', 'value': '24次/分钟'}},
        ])
        self.assertEqual([x['fields'] for x in result['facts']], [
            {'name': 'T', 'value': '37.2', 'unit': '℃'},
            {'name': 'BP', 'value': '87/59', 'unit': 'mmHg'},
            {'name': 'R', 'value': '24', 'unit': '次/分钟'},
        ])
        self.assertEqual(result['facts'][0]['normalized']['value'], '37.2')
        self.assertEqual(result['facts'][1]['normalized']['value'], '87/59')
        for fact in result['facts']:
            self.assertIn(fact['fields']['value'], vitals['full_text'])
            self.assertIn(fact['fields']['unit'], vitals['full_text'])
            f.revalidate_stored_fact(fact, {a['atom_id']: a for a in work['atoms']})
        lab = source_unit(11, '54.70 g/L')
        _, result = extract(lab, [{'dimension': 'lab_result',
                                   'fields': {'name': '总蛋白', 'result': '54.70 g/L'}}])
        self.assertEqual(result['facts'][0]['fields'],
                         {'name': '总蛋白', 'result': '54.70', 'unit': 'g/L', 'report_time': '2024-07-16'})
        self.assertEqual(result['facts'][0]['normalized']['result'], '54.70')

    def test_rule_path_and_ambiguous_units(self):
        for dimension, field, raw, unit in [
            ('lab_result', 'result', '54.70 g/L', 'g/L'),
            ('vital_sign', 'value', '37.2℃', '℃')]:
            with self.subTest(dimension=dimension):
                fields = {'name': '总蛋白' if dimension == 'lab_result' else '体温', field: raw}
                f.enrich_cells(dimension, fields)
                self.assertEqual((fields[field], fields['unit']), (raw[:-len(unit)].strip(), unit))
                self.assertEqual(f.normalize(fields)[0][field], raw[:-len(unit)].strip())
        fields = {'name': '体温', 'value': '37.2℃', 'unit': '°C'}
        f.enrich_cells('vital_sign', fields)
        self.assertEqual(fields['value'], '37.2℃')
        fields = {'name': '总蛋白', 'result': '54.70 g/L', 'unit': 'mg/L'}
        f.enrich_cells('lab_result', fields)
        self.assertEqual(fields['result'], '54.70 g/L')
        lab = source_unit(11, '54.70 g/L')
        lab.update(unit_type='table', full_text='项目 结果\n总蛋白 54.70 g/L',
                   table_ref={'raw_structure': {'rows': [['项目', '结果'], ['总蛋白', '54.70 g/L']]}})
        work = f.build_work(snapshot([lab]))[0]
        def mapped(task, context, *args):
            return ({'series': [{'dimension': 'lab_result',
                                 'columns': {'name': 0, 'result': 1}}],
                     'ignored_columns': [], 'semantic_columns': []}, META)
        result = f.advance(work, {}, 'v', {}, mapped,_task=f.FACT_EXTRACT_TASK)
        fact = next(x for x in result['facts'] if x['dimension'] == 'lab_result')
        self.assertEqual((fact['fields']['result'], fact['fields']['unit']), ('54.70', 'g/L'))
        self.assertEqual(fact['normalized']['result'], '54.70')

    def test_real_label_trim_and_identity_merge(self):
        entries = []
        for i, name in enumerate(('性别：', '性别')):
            u = source_unit(3, '性别：男')
            u = {**u, 'unit_id': f'{u["unit_id"]}:{i}'}
            work, result = extract(u, [{'dimension': 'basic_info',
                                        'fields': {'name': name, 'value': '男'}}])
            self.assertEqual(result['facts'][0]['fields']['name'], '性别')
            entries.append((str(i), result['facts'][0]))
        self.assertEqual(len(f.merge_identity_facts(entries)), 1)

    def test_real_merged_lab_rejected_with_specific_reason(self):
        u = source_unit(9, '红细胞2.63')
        text = u['full_text']
        merged = text[text.index('红细胞2.63'):text.index('。提示血小板减少')]
        _, result = extract(u, [{'dimension': 'lab_result',
                                 'fields': {'name': '血分析+有核红', 'result': merged}}])
        self.assertEqual(result['facts'], [])
        self.assertEqual(result['outcomes'][0]['reason_code'], 'LAB_ITEMS_MERGED')

    def test_narrative_and_checkbox_are_no_fact_but_homepage_code_counts(self):
        u = source_unit(3, '入院情况：')
        value = u['full_text'].split('入院情况：', 1)[1].split('。查体', 1)[0]
        _, result = extract(u, [{'dimension': 'basic_info',
                                 'fields': {'name': '入院情况', 'value': value}}])
        self.assertEqual(result['facts'], [])
        self.assertEqual((result['outcomes'][0]['status'], result['outcomes'][0]['reason_code']),
                         ('no_fact', 'NOT_COUNTED_BY_RULE'))
        self.assertFalse(f.not_counted({'dimension': 'basic_info',
                                        'fields': {'name': '入院病情', 'value': '1'}},
                                       {'document_type': '病案首页'}))
        self.assertTrue(f.not_counted({'dimension': 'basic_info',
                                       'fields': {'name': '手术核对', 'value': '是'}},
                                      {'text': '手术核对 □否 ☑是', 'document_type': '核查表'}))


if __name__ == '__main__':
    unittest.main()
