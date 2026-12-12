"""Pasted name lists in record writing: host lookup, delivery, [L] coverage and prior sections.

Synthetic originals and transport; no model, no database. Three object types
(medication, charge, lab test) use the same lookup.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services import name_list
from app.services.material_blocks import record_writing as writing, full_read
from app.services import author_result_service as author
from app.services.skill_result_view_service import author_view
from app.services.run_fields import schema_field
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from tests.unit.test_record_writing import engine, original, record_resolver, version

ROWS = ['#药品信息 药品名称:0.9%氯化钠注射液 剂量:100ml',
        '#药品信息 药品名称:注射用艾司奧美拉唑钠 剂量:40mg',
        '#药品信息 药品名称:异甘草酸镁注射液 剂量:150mg',
        '病程记录：患者一般情况可。']
LIST = ('(集采)注射用艾司奥美拉唑钠(40mg/奥一明)\n0.9%氯化钠注射液(100ml:0.9g/山东科伦)\n'
        '0.9%氯化钠注射液(10ml)\n异甘草酸镁注射液(天晴甘美)\n开塞露(20ml)')
FIELD = dict(key='ask_0123abcd', label='本月重点药品名单', name_list=True, list_section='票务安排')
OTHER = dict(key='ask_89abcdef', label='关注重点', example='')
OPTIONS = dict(record_writing_generation_mode='sections', record_writing_semantic_review=False,
               record_writing_optional_missing_check=False)
OUTPUT = {
    'context': '## 活动背景\n患者使用0.9%氯化钠注射液。[S1]',
    'ticketing': '## 票务安排\n【L1】注射用艾司奥美拉唑钠：合理。[S2]\n- 【L2】0.9%氯化钠注射液：合理。[S1]\n'
                 '异甘草酸镁注射液：不在名单。[S3]',
    'handoff': '## 场地交接\n命中药品均合理。[S4]',
}


def list_version(section='票务安排'):
    v = version()
    v['input_schema'] = dict(v['input_schema'], fields=[*v['input_schema']['fields'],
        schema_field(dict(FIELD, list_section=section)), schema_field(OTHER)])
    return v


def host(rows=ROWS, text=LIST, *, other=None, v=None, windowed=False):
    """The real constructor: the saved run row and the version's declared fields drive the list."""
    materials = [original(t, 'u' + str(i), 'r' + str(i)) for i, t in enumerate(rows)]
    seed = engine(materials)
    if windowed:
        seed.context['source_kind'] = 'mda_medcase'
    general = {**({FIELD['key']: text} if text is not None else {}), **({OTHER['key']: other} if other else {})}
    row = dict(options_json=writing.encoded(OPTIONS), inputs_json=json.dumps(dict(general_input=general)),
               created_at=None)
    ctx = SimpleNamespace(run_id='run', encounter_context=seed.context, runtime_options={}, options={})
    with patch.object(writing, 'fetch_one', return_value=row), \
            patch('app.services.material_blocks.full_read.build_manifest', return_value=seed.manifest), \
            patch('app.services.tool_runtime.bound_record_reader.BoundRecordReader', return_value=seed.reader):
        e = writing.RecordWriting(conn=Mock(), run_ctx=ctx, version=v or list_version(), tool_set=seed.tools,
            registry=seed.registry, budget=ToolLoopBudget(SimpleNamespace()), prompt=seed.prompt,
            user_input=seed.user_input, call_model=Mock(), kwargs=seed.kwargs, cancelled=lambda: False,
            max_steps=30)
    e.save = Mock()
    if windowed:
        e.reader.read.side_effect = [dict(items=[deepcopy(item)], complete=True) for item in materials]
    else:
        e.reader.read.return_value = dict(items=deepcopy(materials), complete=True)
    return e


def project(e, data):
    return author.project_record_writing(e.version, json.loads(writing.encoded(data['output_object'])))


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

    def test_only_an_item_opening_with_its_mark_counts_and_only_that_form_is_removed(self):
        for text, expected in (('【L1】甲：合理', 'L1'), ('- 【L2】乙：合理', 'L2'), ('1. **【L3】丙**：合理', 'L3'),
                               ('| 【L4】丁 | 合理 |', 'L4'), ('（2）【L5】戊：合理', 'L5'),
                               ('命中清单：甲【L1】。[S1]', None), ('甲【L1】：合理', None), ('甲(L1)乙', None),
                               ('1' * 60 + 'x', None)):
            with self.subTest(text=text):
                self.assertEqual(name_list.item_mark(text), expected)
        self.assertEqual(name_list.without_marks('【L1】甲：合理（L2）(L3)[L4]'), '甲：合理（L2）(L3)[L4]')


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
        self.assertEqual(sorted(e.source_claims), ['S1', 'S2', 'S3', 'S4', 'S5'])
        self.assertEqual(e.source_claims['S5']['source_ref'], 'run_input:run_time')
        systems = [r[0]['content'] for r in requests]
        self.assertIn('“票务安排”一节对hits中的每一项逐一评价', systems[1])
        self.assertIn('条目以其编号开头', systems[1])
        self.assertIn('逐项评价在“票务安排”一节', systems[0])
        # The id rule is appended to the evaluated section's own requirement as sent; the saved one is not touched.
        sent = [json.loads(r[1]['content'])['sections'][0] for r in requests]
        saved = writing.section_requirements(e.version, shape=e.shape)
        rule = writing.NAME_LIST_SECTION_REQUIREMENT
        self.assertEqual({row['key']: row['requirement'] for row in sent}, {
            'context': saved['context'], 'ticketing': saved['ticketing'] + '\n' + rule, 'handoff': saved['handoff']})
        self.assertNotIn(rule, json.dumps(e.version, ensure_ascii=False))
        report = data['output_object']['record_writing']['name_list']
        self.assertEqual(report['delivered'], ['L1', 'L2', 'L3'])
        self.assertEqual(report['not_found'], ['开塞露'])
        notes = project(e, data)['supplementary_notes']
        self.assertEqual(notes[0], '名单「本月重点药品名单」共 4 项：病历原文中检索到 3 项，「票务安排」已逐项评价 2 项。')
        self.assertIn('未能按编号确认逐项评价，需人工核对：异甘草酸镁注射液', notes[1])
        self.assertIn('未检索到（只按名称原样查找', notes[2])
        self.assertIn('开塞露', notes[2])

    def test_projection_hides_marks_and_carries_notes_to_views_and_text(self):
        e = host()
        _, data = run(e)
        view = project(e, data)
        self.assertNotIn('【L', view['sections']['ticketing'])
        self.assertIn('注射用艾司奥美拉唑钠：合理。', view['sections']['ticketing'])
        notes = view['supplementary_notes']
        self.assertIn('已逐项评价 2 项', notes[0])
        self.assertTrue(writing.render_author(view).endswith(notes[-1]))
        shown = author_view(dict(view, revision=0))
        self.assertEqual(shown['supplementary_notes'], notes)
        self.assertNotIn('【L', shown['sections'][1]['text'])

    def test_mark_in_blocked_or_other_section_is_not_coverage(self):
        output = dict(OUTPUT, ticketing='## 票务安排\n【L1】注射用艾司奥美拉唑钠：合理。[S99]\n0.9%氯化钠注射液：合理。[S1]',
                      handoff='## 场地交接\n【L2】0.9%氯化钠注射液已评价。[S4]')
        e = host()
        _, data = run(e, output)
        notes = project(e, data)['supplementary_notes']
        self.assertIn('已逐项评价 0 项', notes[0])
        self.assertIn('需人工核对：注射用艾司奥美拉唑钠、0.9%氯化钠注射液、异甘草酸镁注射液', notes[1])

    def test_recap_line_is_not_an_evaluation_and_readback_follows_the_shown_body(self):
        # Review P1-2: a recap "命中清单：甲【L1】" must not count; the count follows what readers see.
        e = host()
        output = dict(OUTPUT, ticketing='## 票务安排\n命中清单：注射用艾司奥美拉唑钠【L1】。[S2]\n'
                                         '【L2】0.9%氯化钠注射液：合理。[S1]')
        _, data = run(e, output)
        report = json.loads(writing.encoded(data['output_object']))
        notes = author.project_record_writing(e.version, report)['supplementary_notes']
        self.assertIn('已逐项评价 1 项', notes[0])
        self.assertIn('需人工核对：注射用艾司奥美拉唑钠、异甘草酸镁注射液', notes[1])
        # If the readback hides the evaluated item, the notes no longer count it.
        for segment in report['record_writing']['segments']:
            if segment['text'].startswith('【L2】'):
                segment['evidence_refs'] = ['S99']
                segment['text'] = segment['text'].replace('[S1]', '[S99]')
        hidden = author.project_record_writing(e.version, report)
        self.assertNotIn('0.9%氯化钠注射液：合理', hidden['sections']['ticketing'])
        self.assertIn('已逐项评价 0 项', hidden['supplementary_notes'][0])

    def test_item_with_only_marker_and_citation_is_not_an_evaluation(self):
        # Review P1-2 closure: an item left with no words once marks and citations go is not counted.
        for empty in ('【L1】[S2]', '【L1】'):
            with self.subTest(empty=empty):
                e = host()
                output = dict(OUTPUT, ticketing='## 票务安排\n' + empty + '\n【L2】0.9%氯化钠注射液：合理。[S1]')
                _, data = run(e, output)
                notes = project(e, data)['supplementary_notes']
                self.assertIn('已逐项评价 1 项', notes[0])
                self.assertIn('需人工核对：注射用艾司奥美拉唑钠、异甘草酸镁注射液', notes[1])
        self.assertTrue(name_list.has_item_body('**名称**：评价'))
        for shown in ('', ' - ', '1. **：**', '| | |', '[S2]。'):
            self.assertFalse(name_list.has_item_body(shown), shown)

    def test_prior_sections_reach_later_requests_without_markers(self):
        requests, _ = run(host())
        bodies = [json.loads(r[1]['content']) for r in requests]
        self.assertNotIn('prior_sections', bodies[0])
        self.assertEqual(bodies[1]['prior_sections'], [dict(title='活动背景', text='患者使用0.9%氯化钠注射液。')])
        self.assertEqual(bodies[2]['prior_sections'][1], dict(title='票务安排', text=(
            '注射用艾司奥美拉唑钠：合理。\n- 0.9%氯化钠注射液：合理。\n异甘草酸镁注射液：不在名单。')))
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
        for v, text in ((version(), LIST), (list_version(), None), (list_version(), ' \n ')):
            with self.subTest(text=text):
                e = host(text=text, v=v)
                requests, data = run(e)
                self.assertNotIn('name_list', e.batches[0]['body'])
                self.assertNotIn('name_list', data['output_object']['record_writing'])
                self.assertNotIn('name_list', requests[1][0]['content'])
                self.assertFalse([r for r in requests if writing.NAME_LIST_SECTION_REQUIREMENT in r[1]['content']])

    def test_without_a_list_bracket_ids_in_prose_stay_in_prior_sections(self):
        # Review P1-4: "（L1）" and "(L2)" are ordinary text in a skill without a list.
        e = host(text=None)
        output = dict(OUTPUT, context='## 活动背景\n患者住（L1）病区，(L2)床。[S1]')
        requests, _ = run(e, output)
        self.assertEqual(json.loads(requests[1][1]['content'])['prior_sections'][0]['text'], '患者住（L1）病区，(L2)床。')
        e = host()
        output = dict(output, context='## 活动背景\n【L1】患者住（L1）病区，(L2)床。[S1]')
        requests, _ = run(e, output)
        self.assertEqual(json.loads(requests[1][1]['content'])['prior_sections'][0]['text'], '患者住（L1）病区，(L2)床。')

    def test_list_is_not_a_citable_answer_and_is_not_repeated_in_requests(self):
        # Review P1-3, through the real constructor: other answers stay citable, the list does not.
        e = host(other='肝功能')
        requests, data = run(e)
        answers = [row for row in e.run_input_rows.values() if row['document_type'] == '使用者填写']
        self.assertEqual([row['text'] for row in answers], ['关注重点：肝功能'])
        self.assertEqual([c['source_ref'] for c in e.source_claims.values() if c['source_kind'] == 'run_input'],
                         ['run_input:answers', 'run_input:run_time'])
        for request in requests:
            self.assertNotIn('开塞露', request[1]['content'])  # the not-found entry never reaches the model
        e = host()
        requests, _ = run(e)
        self.assertEqual([c['source_ref'] for c in e.source_claims.values() if c['source_kind'] == 'run_input'],
                         ['run_input:run_time'])
        # A hit cannot be cited through the pasted list.
        with self.assertRaises(ValueError):
            e.source('S' + str(len(e.source_claims) + 1))

    def test_writing_block_omits_the_list_other_runtimes_keep_it(self):
        from app.services.run_fields import split_inputs
        inputs = {FIELD['key']: LIST, OTHER['key']: '肝功能', 'encounter': 'x'}
        rest, block, items = split_inputs(list_version(), dict(inputs))
        self.assertNotIn('开塞露', block)
        self.assertIn('关注重点：肝功能', block)
        self.assertEqual([item['value'] for item in items], [LIST.strip(), '肝功能'])
        self.assertEqual(rest, {'encounter': 'x'})
        other = list_version()
        other['skill_config'] = dict(other['skill_config'], creation_intent=dict(kind='check'))
        self.assertIn('开塞露', split_inputs(other, dict(inputs))[1])

    def test_missing_evaluated_section_sends_no_evaluation_request(self):
        # Review note: whole mode would otherwise ask for a section the report does not have.
        e = host(v=list_version('不存在的部分'))
        e.generation_mode = 'whole'
        e.prepare()
        self.assertNotIn('name_list', e.batches[0]['body'])
        self.assertNotIn('name_list', json.loads(e.generation_messages()[1]['content']))
        self.assertNotIn('逐一评价', e.generation_messages()[0]['content'])
        notes = name_list.coverage_notes(e.name_list_report(), set())['notes']
        self.assertIn('不在本报告中', notes[1])

    def test_run_answer_is_read_from_the_declared_field(self):
        v = dict(input_schema=dict(fields=[schema_field(FIELD)]))
        row = dict(inputs_json=json.dumps(dict(general_input={FIELD['key']: LIST})))
        self.assertEqual([e['name'] for e in writing.name_list_input(v, row)],
                         ['注射用艾司奥美拉唑钠', '0.9%氯化钠注射液', '异甘草酸镁注射液', '开塞露'])
        self.assertEqual(writing.name_list_input(dict(input_schema=dict(fields=[])), row), [])
        self.assertEqual(writing.name_list_input(v, dict(inputs_json='{}')), [])

    def test_evaluated_direct_request_lists_every_hit_original(self):
        # Six orders of one listed drug: the evaluated and whole requests carry all six, others five.
        rows = ['#药品信息 药品名称:注射用艾司奥美拉唑钠 剂量:40mg 日期:07-2' + str(i) for i in range(6)]
        rows += ['病程记录：患者一般情况可。']
        e = host(rows=rows)
        requests, data = run(e, dict(OUTPUT, ticketing='## 票务安排\n【L1】注射用艾司奥美拉唑钠：合理。[S1]'))
        self.assertEqual(data['status'], 'success')
        every = e.name_list['hits'][0]['refs']
        self.assertEqual(len(every), 6)
        shared = e.batches[0]['body']['name_list']['hits'][0]
        self.assertEqual((shared['refs'], shared['more_refs']), (every[:5], 1))
        bodies = {json.loads(r[1]['content'])['sections'][0]['key']: (r[0]['content'], json.loads(r[1]['content']))
                  for r in requests}
        system, body = bodies['ticketing']
        self.assertEqual(body['name_list']['hits'][0], dict(id='L1', name='注射用艾司奥美拉唑钠', refs=every))
        self.assertIn(writing.NAME_LIST_REFS_ALL, system)
        self.assertNotIn(writing.NAME_LIST_REFS_PART, system)
        for key in ('context', 'handoff'):
            self.assertEqual(bodies[key][1]['name_list']['hits'][0]['refs'], every[:5])
        # The sent body is the one hashed and receipted.
        part = next(p for p in e.generation_parts if p['section_key'] == 'ticketing')
        self.assertEqual(part['sent_body_hash'], part['body_hash'])
        self.assertEqual(part['body_hash'], writing.hashlib.sha256(writing.encoded(body).encode()).hexdigest())
        # The budget estimate is measured on the same construction.
        e = host(rows=rows)
        e.prepare()
        estimated = next(s for s in e.steps if s['step'] == 'record_writing_packing')['direct_inputs_estimated']
        messages = e.generation_messages('ticketing')
        self.assertEqual(json.loads(messages[1]['content'])['name_list']['hits'][0]['refs'], every)
        self.assertEqual(estimated[1], e.request_size(messages, e.generation_tools()))
        # Whole mode is the evaluated request too.
        e = host(rows=rows)
        e.generation_mode = 'whole'
        e.prepare()
        messages = e.generation_messages()
        self.assertEqual(json.loads(messages[1]['content'])['name_list']['hits'][0]['refs'], every)
        self.assertIn(writing.NAME_LIST_REFS_ALL, messages[0]['content'])
        self.assertEqual(e.batches[0]['body']['name_list']['hits'][0]['refs'], every[:5])
        # A window still carries at most five, and says it is part.
        window = e.subset(e.batches[0], list(e.batches[0]['mapping']))
        self.assertEqual(window['body']['name_list']['hits'][0]['refs'], every[:5])
        e.draft_batches = [window]
        system = e.generation_messages('ticketing', batch=window)[0]['content']
        self.assertIn(writing.NAME_LIST_REFS_PART, system)



BIG = '原文。' * 1100


class NameListWindowedTests(unittest.TestCase):
    def windowed(self, rows):
        e = host(rows, windowed=True)
        e.budget.max_input = 4500
        e.prepare()
        self.assertGreater(len(e.draft_batches), 1)
        return e

    def test_evaluated_section_without_drafts_still_gets_its_hits(self):
        # Review P1-1: no window drafted the evaluated section, yet a hit exists.
        e = self.windowed(['注射用艾司奥美拉唑钠40mg。' + BIG, '病程记录一。' + BIG, '病程记录二。' + BIG])
        hit_ref = e.name_list['hits'][0]['refs'][0]
        requests = []

        def model(messages, tools, **kwargs):
            e.budget.input_sent(messages)
            body = json.loads(messages[1]['content'])
            requests.append(body)
            if 'drafts' not in body:  # drafts: never for 票务安排
                ref = body['materials'][-1]['ref']
                return dict(content=writing.encoded(dict(sections=dict(context=['病程。[' + ref + ']']))),
                            finish_reason='stop')
            section = body['sections'][0]
            if section['key'] == 'ticketing':
                return dict(content='## 票务安排\n【L1】注射用艾司奥美拉唑钠：合理。[' + hit_ref + ']',
                            finish_reason='stop')
            return dict(content='## ' + section['title'] + '\n' + '\n'.join(body['drafts'] or ['无。']),
                        finish_reason='stop')
        e.call_model = model
        with record_resolver(e):
            e.generate()
        ticketing = [b for b in requests if 'drafts' in b and b['sections'][0]['key'] == 'ticketing']
        self.assertEqual(len(ticketing), 1)
        self.assertEqual(ticketing[0]['drafts'], [])
        self.assertIn(hit_ref, [row['ref'] for row in ticketing[0]['materials']])
        self.assertEqual([h['id'] for h in ticketing[0]['name_list']['hits']], ['L1'])
        # The windowed composing request carries the same rule in its section requirement; others do not.
        rule = writing.NAME_LIST_SECTION_REQUIREMENT
        self.assertTrue(ticketing[0]['sections'][0]['requirement'].endswith('\n' + rule))
        others = [b['sections'][0] for b in requests if 'drafts' in b and b['sections'][0]['key'] != 'ticketing']
        self.assertTrue(others)
        self.assertFalse([row for row in others if rule in (row.get('requirement') or '')])
        self.assertTrue(e.section_generated('ticketing'))
        report = e.name_list_report()
        self.assertEqual(report['delivered'], ['L1'])

    def test_hit_never_sent_is_undelivered_not_unevaluated(self):
        # Review P1-1: with no request for the section, nothing counts as delivered.
        e = host()
        e.prepare()
        report = e.name_list_report()
        self.assertEqual(report['delivered'], [])
        result = name_list.coverage_notes(report, set())
        self.assertEqual((result['uncovered'], result['undelivered']), ([], ['L1', 'L2', 'L3']))
        self.assertIn('本次未送入「票务安排」的写作材料', result['notes'][1])

    def test_partly_failed_windowed_section_is_not_prior_text(self):
        # Review P1-4: one of two composing requests failed, so the section is not prior text.
        e = self.windowed(['甲记录。' + BIG, '乙记录。' + BIG, '丙记录。' + BIG])
        composed = []

        def model(messages, tools, **kwargs):
            e.budget.input_sent(messages)
            body = json.loads(messages[1]['content'])
            if 'drafts' not in body:
                rows = ['记录原文' + str(i) + '。[' + row['ref'] + ']' for i, row in enumerate(body['materials'])
                        if row['ref'] in e.batches[0]['mapping']]
                return dict(content=writing.encoded(dict(sections=dict(context=rows * 40, ticketing=rows[:1]))),
                            finish_reason='stop')
            section = body['sections'][0]
            composed.append(body)
            if section['key'] == 'context' and sum(b['sections'][0]['key'] == 'context' for b in composed) > 1:
                return dict(content='', finish_reason='stop')  # the second context request fails twice
            return dict(content='## ' + section['title'] + '\n' + '\n'.join(body['drafts']), finish_reason='stop')
        e.call_model = model
        with record_resolver(e):
            try:
                e.generate()
            except ToolLoopBudgetExceeded:
                pass
        self.assertGreater(e.section_plans['context']['expected'], 1)
        self.assertFalse(e.section_generated('context'))
        later = [b for b in composed if b['sections'][0]['key'] == 'ticketing']
        self.assertTrue(later)
        for body in later:
            self.assertNotIn('甲记录', json.dumps(body.get('prior_sections') or [], ensure_ascii=False))
            self.assertFalse([p for p in body.get('prior_sections') or [] if p['title'] == '活动背景'])


if __name__ == '__main__':
    unittest.main()
