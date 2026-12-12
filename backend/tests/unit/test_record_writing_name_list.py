"""Pasted name lists in record writing: host lookup, delivery, [L] coverage and prior sections.

Synthetic originals and transport; no model, no database. Three object types
(medication, charge, lab test) use the same lookup.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch

from app.services import name_list
from app.services.material_blocks import record_writing as writing, full_read
from app.services import author_result_service as author
from app.services.skill_result_view_service import author_view
from tests.unit.test_record_writing import engine, original, record_resolver

ROWS = ['#药品信息 药品名称:0.9%氯化钠注射液 剂量:100ml',
        '#药品信息 药品名称:注射用艾司奧美拉唑钠 剂量:40mg',
        '#药品信息 药品名称:异甘草酸镁注射液 剂量:150mg',
        '病程记录：患者一般情况可。']
LIST = ('(集采)注射用艾司奥美拉唑钠(40mg/奥一明)\n0.9%氯化钠注射液(100ml:0.9g/山东科伦)\n'
        '0.9%氯化钠注射液(10ml)\n异甘草酸镁注射液(天晴甘美)\n开塞露(20ml)')
FIELD = dict(key='ask_0123abcd', label='本月重点药品名单', name_list=True, list_section='票务安排')
OUTPUT = {
    'context': '## 活动背景\n患者使用0.9%氯化钠注射液。[S1]',
    'ticketing': '## 票务安排\n注射用艾司奥美拉唑钠【L1】：合理。[S2]\n0.9%氯化钠注射液【L2】：合理。[S1]\n'
                 '异甘草酸镁注射液：不在名单。[S3]',
    'handoff': '## 场地交接\n命中药品均合理。[S4]',
}


def host(rows=ROWS, text=LIST):
    materials = [original(t, 'u' + str(i), 'r' + str(i)) for i, t in enumerate(rows)]
    e = engine(materials)
    e.semantic_review = False
    e.optional_missing_check = False
    e.review = dict(status='not_requested', batches=[])
    e.generation_mode = 'sections'
    e.section_requirements = e.requirements()
    e.name_list_entries, e.name_list_field = name_list.parse(text), dict(FIELD)
    e.originals, e.batches = [], []
    e.coverage = full_read.Coverage(e.manifest)
    e.reader.read.return_value = dict(items=deepcopy(materials), complete=True)
    return e


def run(e, output=OUTPUT):
    requests = []

    def model(messages, tools, **kwargs):
        e.budget.reserve_attempt(e.budget.payload(messages, tools, kwargs))
        e.budget.input_sent(messages)
        requests.append(deepcopy(messages))
        body = json.loads(messages[1]['content'])
        return dict(content=output[body['sections'][0]['key']], finish_reason='stop')
    e.call_model = Mock(side_effect=model)
    e.prepare()
    e.generate()
    with record_resolver(e):
        e.audit_prose()
    with patch('app.services.material_blocks.transaction.validate_report', side_effect=lambda *args, **kwargs: dict(
            output_object=deepcopy(args[2]), output='', audit=dict(rejections=[]), warnings=[])):
        return requests, e.validate()


class NameListParseTests(unittest.TestCase):
    def test_split_folds_notes_width_variants_and_duplicates(self):
        entries = name_list.parse('(集采)注射用艾司奥美拉唑钠(40mg/奥一明)；0.9%氯化钠注射液（100ml:0.9g/山东科伦）\n'
                                  '0.9%氯化钠注射液(10ml)，\n\n缬沙坦氨氯地平片(Ⅰ)(瑞心安)、复方A(含B,C)')
        self.assertEqual([e['name'] for e in entries],
                         ['注射用艾司奥美拉唑钠', '0.9%氯化钠注射液', '缬沙坦氨氯地平片', '复方A'])
        self.assertEqual(entries[1]['items'], ['0.9%氯化钠注射液(100ml:0.9g/山东科伦)', '0.9%氯化钠注射液(10ml)'])
        self.assertEqual(name_list.match_key('注射用艾司奧美拉唑钠'), name_list.match_key('注射用艾司奥美拉唑钠'))
        self.assertEqual(name_list.subject('(集采)'), '(集采)')  # a lone note stays as typed

    def test_lookup_is_object_agnostic_and_spelling_only(self):
        originals = [('S1', '#药品信息 药品名称:0.9%氯化钠注射液'), ('S2', '治疗项目名称: 静脉输液（带输液费）'),
                     ('S3', '检验项目: 氨基末端B型利钠肽前体（NT-PROBNP）'), ('S4', '患者无不适')]
        for text, expected, missing in (
                ('生理氯化钠溶液(500ml/四川科伦)\n0.9%氯化钠注射液(10ml)', [('0.9%氯化钠注射液', ['S1'])], ['生理氯化钠溶液']),
                ('静脉输液（带输液费）\n吸氧', [('静脉输液', ['S2'])], ['吸氧']),
                ('NT-proBNP；血培养', [('NT-proBNP', ['S3'])], ['血培养'])):
            with self.subTest(text=text):
                hits, absent = name_list.find(name_list.parse(text), originals)
                self.assertEqual([(h['name'], h['refs']) for h in hits], expected)
                self.assertEqual([h['id'] for h in hits], ['L1'])
                self.assertEqual(absent, missing)

    def test_marks_are_read_and_removed_only_in_bracket_form(self):
        self.assertEqual(name_list.marks('甲【L1】乙(L12)丙L3'), ['L1', 'L12'])
        self.assertEqual(name_list.without_marks('甲【L1】：合理'), '甲：合理')


class NameListWritingTests(unittest.TestCase):
    def test_hits_keep_original_aliases_reach_requests_and_coverage_lists_unevaluated(self):
        e = host()
        requests, data = run(e)
        self.assertEqual(data['status'], 'success')
        listed = e.batches[0]['body']['name_list']
        self.assertEqual([(h['id'], h['name'], h['refs']) for h in listed['hits']],
                         [('L1', '注射用艾司奥美拉唑钠', ['S2']), ('L2', '0.9%氯化钠注射液', ['S1']),
                          ('L3', '异甘草酸镁注射液', ['S3'])])
        # No new citable source was registered for the lookup.
        self.assertEqual(sorted(e.source_claims), ['S1', 'S2', 'S3', 'S4'])
        systems = [r[0]['content'] for r in requests]
        self.assertIn('“票务安排”一节对hits中的每一项逐一评价', systems[1])
        self.assertIn('逐项评价在“票务安排”一节', systems[0])
        report = data['output_object']['record_writing']['name_list']
        self.assertEqual((report['covered'], report['uncovered'], report['undelivered']), (['L1', 'L2'], ['L3'], []))
        self.assertEqual(report['not_found'], ['开塞露'])
        notes = report['notes']
        self.assertEqual(notes[0], '名单「本月重点药品名单」共 4 项：病历原文中检索到 3 项，「票务安排」已逐项评价 2 项。')
        self.assertIn('未逐项写出评价，需人工核对：异甘草酸镁注射液', notes[1])
        self.assertIn('未检索到（只按名称原样查找', notes[2])
        self.assertIn('开塞露', notes[2])

    def test_projection_hides_marks_and_carries_notes_to_views_and_text(self):
        e = host()
        _, data = run(e)
        view = author.project_record_writing(e.version, data['output_object'])
        self.assertNotIn('【L', view['sections']['ticketing'])
        self.assertIn('注射用艾司奥美拉唑钠：合理。', view['sections']['ticketing'])
        notes = data['output_object']['record_writing']['name_list']['notes']
        self.assertEqual(view['supplementary_notes'], notes)
        self.assertTrue(writing.render_author(view).endswith(notes[-1]))
        shown = author_view(dict(view, revision=0))
        self.assertEqual(shown['supplementary_notes'], notes)
        self.assertNotIn('【L', shown['sections'][1]['text'])

    def test_mark_in_blocked_or_other_section_is_not_coverage(self):
        output = dict(OUTPUT, ticketing='## 票务安排\n注射用艾司奥美拉唑钠【L1】：合理。[S99]\n0.9%氯化钠注射液：合理。[S1]',
                      handoff='## 场地交接\n0.9%氯化钠注射液【L2】已评价。[S4]')
        _, data = run(host(), output)
        report = data['output_object']['record_writing']['name_list']
        self.assertEqual(report['covered'], [])
        self.assertEqual(report['uncovered'], ['L1', 'L2', 'L3'])

    def test_prior_sections_reach_later_requests_without_markers(self):
        requests, _ = run(host())
        bodies = [json.loads(r[1]['content']) for r in requests]
        self.assertNotIn('prior_sections', bodies[0])
        self.assertEqual(bodies[1]['prior_sections'], [dict(title='活动背景', text='患者使用0.9%氯化钠注射液。')])
        self.assertEqual(bodies[2]['prior_sections'][1], dict(title='票务安排', text=(
            '注射用艾司奥美拉唑钠：合理。\n0.9%氯化钠注射液：合理。\n异甘草酸镁注射液：不在名单。')))
        self.assertIn(writing.PRIOR_SECTIONS_INSTRUCTION, requests[2][0]['content'])
        self.assertNotIn(writing.PRIOR_SECTIONS_INSTRUCTION, requests[0][0]['content'])
        # The admitted request is the one sent: the prior text is in the measured payload.
        self.assertIn('异甘草酸镁注射液：不在名单。', requests[2][1]['content'])

    def test_window_subset_and_evaluated_section_batches_carry_hit_originals(self):
        e = host()
        e.prepare()
        full = e.batches[0]
        window = e.subset(full, ['S1', 'S4'])
        self.assertEqual([h['id'] for h in window['body']['name_list']['hits']], ['L2'])
        self.assertNotIn('name_list', e.subset(full, ['S4'])['body'])
        e.draft_windows = [dict(status='processed', drafts={
            'ticketing': [dict(text='氯化钠已用。', refs=['S1'])], 'handoff': [dict(text='一般情况可。', refs=['S4'])]})]
        ticketing, handoff = e.shape.sections[1], e.shape.sections[2]
        [batch] = e.section_batches(ticketing)
        self.assertEqual(list(batch['mapping']), ['S1', 'S2', 'S3'])
        self.assertEqual([h['id'] for h in batch['body']['name_list']['hits']], ['L1', 'L2', 'L3'])
        [other] = e.section_batches(handoff)
        self.assertEqual(list(other['mapping']), ['S4'])

    def test_unchanged_without_list_or_answer(self):
        for entries in ((), name_list.parse('')):
            e = host()
            e.name_list_entries = entries
            requests, data = run(e)
            self.assertNotIn('name_list', e.batches[0]['body'])
            self.assertNotIn('name_list', data['output_object']['record_writing'])
            self.assertNotIn('name_list', requests[1][0]['content'])

    def test_run_answer_is_read_from_the_declared_field(self):
        from app.services.run_fields import schema_field
        v = dict(input_schema=dict(fields=[schema_field(FIELD)]))
        row = dict(inputs_json=json.dumps(dict(general_input={FIELD['key']: LIST})))
        self.assertEqual([e['name'] for e in writing.name_list_input(v, row)],
                         ['注射用艾司奥美拉唑钠', '0.9%氯化钠注射液', '异甘草酸镁注射液', '开塞露'])
        self.assertEqual(writing.name_list_input(dict(input_schema=dict(fields=[])), row), [])
        self.assertEqual(writing.name_list_input(v, dict(inputs_json='{}')), [])


if __name__ == '__main__':
    unittest.main()
