from tests.support import test_env  # noqa: F401

import json
import unittest
from copy import deepcopy

from pydantic import ValidationError

from app.schemas.author_shape import AuthorShape, PENDING, confirmed_shape, output_hash, shape_hash
from app.schemas.authoring_form import AuthoringFormInput
from app.services import author_result_service as svc

ROW = dict(kind='row', conclusion=dict(label='点评结论', options=['合理', '不适宜处方', '超常处方']),
           fields=[dict(key='problems', label='存在问题', type='cited_text'),
                   dict(key='kinds', label='问题类别', type='choice', options=['剂量', '疗程'], multi=True),
                   dict(key='advice', label='干预建议', type='text')])


def check_items(*items, status='complete'):
    return dict(schema_version='check_items/v1', completion=dict(status=status), items=list(items))


def item(label, code, conclusion, basis=()):
    return dict(check_label=label, conclusion_code=code, conclusion=conclusion, reason='原因' + label,
                recommendation='建议' + label, basis=list(basis))


ROW_BASIS = dict(source_ref='table_x', source_kind='table_object', source_role='object', row=12, value='处方号：1；奥美拉唑 40mg qd')
KB_BASIS = dict(source_ref='src1', source_kind='reference', source_role='reference', document_name='指导原则.pdf',
                page_no=3, excerpt='奥美拉唑 20mg qd')


def version(shape=ROW, prompt='# 测试\n\n## 输出要求\n每张处方一行。\n\n## 依据资料说明\n指南'):
    return dict(output_schema_json=json.dumps(dict(result_contract=dict(kind='text'), author_shape=shape), ensure_ascii=False),
                logic_notes=prompt)


def reply(args):
    return dict(tool_calls=[dict(function=dict(name='submit_result', arguments=json.dumps(args, ensure_ascii=False)))])


class ShapeTests(unittest.TestCase):
    def test_new_sections_default_all_row_default_unchanged(self):
        shape = AuthorShape.model_validate(dict(kind='sections', sections=[dict(key='s1', title='评价')]))
        self.assertEqual(shape.show, 'all')
        self.assertNotIn('只写记录里判为问题提示', svc.platform_rules(shape))
        self.assertEqual(AuthorShape.model_validate(ROW).show, 'problems_only')
        self.assertIn('只写记录里判为问题提示', svc.platform_rules(AuthorShape.model_validate(ROW)))

    def test_saved_sections_and_confirmations_keep_old_show_and_hash(self):
        raw = dict(kind='sections', sections=[dict(key='s1', title='评价')], show='problems_only')
        shape = AuthorShape.model_validate(raw)
        confirmation = dict(shape_hash=shape_hash(shape), output_hash=output_hash('报告'))
        for value in (raw, {k: v for k, v in raw.items() if k != 'show'}):
            form = AuthoringFormInput(author_shape=value, author_shape_confirmation=confirmation, output='报告')
            restored = AuthoringFormInput.model_validate(form.model_dump())
            self.assertIsNotNone(confirmed_shape(restored.author_shape, restored.author_shape_confirmation, '报告'))
            self.assertEqual(restored.author_shape.show, 'problems_only')
            self.assertEqual(svc.version_shape(version(value)).show, 'problems_only')
        changed = shape.model_copy(update=dict(show='all'))
        self.assertIsNone(confirmed_shape(changed, confirmation, '报告'))

    def test_reserved_and_duplicate_labels_are_rejected(self):
        with self.assertRaises(ValidationError):
            AuthorShape.model_validate(dict(kind='row', conclusion=dict(options=['合理', PENDING])))
        with self.assertRaises(ValidationError):
            AuthorShape.model_validate(dict(kind='row', fields=[dict(key='a', label='问题', type='text'),
                                                                 dict(key='b', label='问题', type='text')]))
        with self.assertRaises(ValidationError):
            AuthorShape.model_validate(dict(kind='sections', fields=[dict(key='a', label='问题', type='text')]))

    def test_confirmation_binds_shape_and_output_text(self):
        shape = AuthorShape.model_validate(ROW)
        confirmation = dict(shape_hash=shape_hash(shape), output_hash=output_hash('每张处方一行'))
        self.assertIsNotNone(confirmed_shape(shape, confirmation, '每张处方一行'))
        self.assertIsNone(confirmed_shape(shape, confirmation, '每张处方一行，加一列'))
        changed = AuthorShape.model_validate({**ROW, 'show': 'all'})
        self.assertIsNone(confirmed_shape(changed, confirmation, '每张处方一行'))

    def test_form_omits_absent_shape_so_old_hashes_stay(self):
        dumped = AuthoringFormInput().model_dump()
        self.assertNotIn('author_shape', dumped)
        self.assertNotIn('author_shape_confirmation', dumped)


class OrganizeTests(unittest.TestCase):
    def test_sources_keep_frozen_locations_through_all_three_adapters_and_view(self):
        from copy import deepcopy
        from app.services.skill_result_view_service import author_view
        location = dict(version_id='v1', parse_run_id='p1', page_no=4, unit_id='u1', start=0, end=3,
            locator=dict(kind='snapshot_detail', version_id='v1', detail_id='d1'),
            locators=[dict(unit_id='u1')], original_locations=[dict(locator=dict(detail_id='d1'), start=5, end=8)],
            physical_spans=[dict(page_no=4, unit_id='u1')], coordinates=dict(bbox=[1, 2, 3, 4]),
            location=dict(sheet='Sheet1', row=2), row=2, column_name='药品', cell_ref='c1', fields={'药品': '合成'},
            document_id='doc1', chunk_id='chunk1', rule_id='rule1', skill_version_id='sv1', source_locator=dict(section=1))
        source = dict(location, source_ref='receipt1', excerpt='合成原文')
        before = deepcopy(source)
        refs = svc._Refs()
        svc._check_items(check_items(item('合成', 'issue', '问题', [dict(source, source_kind='table_object')])), refs)
        svc._record_report(dict(facts=[dict(fact_id='f', assertion='合成事实', record_refs=[source])]), refs)
        svc._text('结果[[source:receipt1]]', refs, [source])
        for key in ('P1', 'R1', 'S1'):
            for field, value in location.items():
                self.assertEqual(refs.sources[key][field], value, (key, field))
        raw = dict(shape=ROW, state='done', refs=refs.sources, values={}, sections={}, sources={})
        self.assertEqual(author_view(raw)['refs'], refs.sources)
        self.assertEqual(source, before)

    def test_same_quote_in_two_cells_keeps_both_source_identities(self):
        refs = svc._Refs()
        bases = [dict(ROW_BASIS, quote='同值', cell_ref=cell, column_name=column)
                 for cell, column in [('c1', '药品'), ('c2', '备注')]]
        svc._check_items(check_items(item('检查', 'issue', '问题', bases)), refs)
        self.assertEqual([s['cell_ref'] for s in refs.sources.values()], ['c1', 'c2'])

    def test_bare_source_lists_are_removed_without_removing_prose_or_unissued_ids(self):
        issued = {'R1', 'R4', 'R5', 'F2'}
        for text, expected in [('用量偏大。出处：R1、R4、R5', '用量偏大。'),
                               ('判断\n出处：F2\n保留正文', '判断\n\n保留正文'),
                               ('用量偏大 出处：R1。仍需核对', '用量偏大。仍需核对'),
                               ('出处：R1方案有缺陷', '出处：R1方案有缺陷'),
                               ('正文出处：R9', '正文出处：R9'),
                               ('出处：R1、R9', '出处：R1、R9')]:
            with self.subTest(text=text):
                self.assertEqual(svc._prose(text, issued), expected)

    def test_text_manual_reasons_survive_arrangement_and_excel_without_entering_body(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from app.services.evidence_floor_service import apply_evidence_floor
        from app.services.skill_result_view_service import author_view, author_rows_xlsx
        raw = '1. 安全性：不合理。\n\n报告结束'
        result = apply_evidence_floor(dict(output=raw))
        shape = dict(kind='sections', sections=[dict(key='s1', title='安全性', cited=False)], show='all')
        out = svc.organize(version(shape), result, call_model=lambda m, t: reply({'安全性': raw}))
        self.assertEqual(out['sections']['s1'], raw)
        self.assertEqual(out['state'], 'manual_required')
        view = author_view(out)
        book = load_workbook(BytesIO(author_rows_xlsx(shape, [dict(label='报告', display=PENDING, view=view)])))
        rows = list(book.active.values)
        self.assertEqual(rows[0][3], '需人工核实')
        self.assertEqual(rows[1][2], raw)
        self.assertIn(result['output_object']['manual_review']['items'][0]['reasons'][0], rows[1][3])

    def test_version_without_shape_is_untouched(self):
        self.assertIsNone(svc.organize(dict(output_schema_json='{}'), dict(status='success', output='x'),
                                       call_model=lambda *a: self.fail('no model call')))

    def test_check_items_are_arranged_with_only_real_sources(self):
        result = dict(status='success', output_object=check_items(
            item('剂量', 'issue', '超剂量', [ROW_BASIS, KB_BASIS]), item('适应证', 'no_concern', '有适应证', [ROW_BASIS])))
        seen = {}

        def model(messages, tools):
            seen['messages'], seen['tools'] = messages, tools
            return reply({'点评结论': '不适宜处方', '存在问题': '剂量：奥美拉唑40mg超量（依据：P1、B1）', '问题类别': ['剂量'], '干预建议': '减量（出处：B1）',
                          '_sources': {'存在问题': ['P1', 'B1'], '干预建议': []}})
        out = svc.organize(version(), result, call_model=model)
        self.assertEqual(out['state'], 'done')
        self.assertEqual(out['conclusion'], '不适宜处方')
        self.assertEqual(out['values'], dict(problems='剂量：奥美拉唑40mg超量', kinds=['剂量'], advice='减量'))
        self.assertEqual(out['sources']['problems'], ['P1', 'B1'])
        self.assertEqual(set(out['refs']), {'P1', 'B1'})
        self.assertEqual(out['refs']['B1']['quote'], '奥美拉唑 20mg qd')
        user = seen['messages'][1]['content']
        self.assertIn('P1（原表第12行）', user)
        self.assertIn('B1【指导原则.pdf 第3页】', user)
        self.assertIn('每张处方一行', seen['messages'][0]['content'])
        self.assertIn(PENDING, seen['tools'][0]['function']['parameters']['properties']['点评结论']['enum'])

    def test_pending_and_unsourced_text_become_manual(self):
        result = dict(status='success', output_object=check_items(item('剂量', 'manual_required', '缺体重', [ROW_BASIS])))
        out = svc.organize(version(), result, call_model=lambda m, t: reply(
            {'点评结论': PENDING, '存在问题': '缺体重无法判断剂量', '问题类别': [], '干预建议': '', '_sources': {}}))
        self.assertEqual(out['state'], 'manual_required')
        self.assertEqual(out['conclusion'], PENDING)
        self.assertEqual(out['unverified'], ['problems'])
        self.assertIn('按记录或规则需人工判断', out['reasons'])

    def test_bad_submission_is_retried_once_then_marked_manual_with_raw(self):
        result = dict(status='success', output_object=check_items(item('剂量', 'issue', '超量', [ROW_BASIS])))
        calls = []

        def model(messages, tools):
            calls.append(messages)
            return reply({'点评结论': '很好'})
        out = svc.organize(version(), result, call_model=model)
        self.assertEqual(len(calls), 2)
        self.assertIn('交结果不符合平台规则', calls[1][-1]['content'])
        self.assertEqual(out['state'], 'manual_required')
        self.assertIn('很好', out['raw'])

    def test_a_failed_retry_keeps_the_first_failure(self):
        result = dict(status='success', output_object=check_items(item('剂量', 'issue', '超量', [ROW_BASIS])))
        failures = iter([TimeoutError('llm_stream_deadline'), TimeoutError('author_result_budget_exhausted')])

        def model(messages, tools):
            raise next(failures)
        out = svc.organize(version(), result, call_model=model)
        self.assertIn('整理调用失败', out['reasons'][0])
        self.assertIn('llm_stream_deadline', out['raw'])
        self.assertIn('author_result_budget_exhausted', out['raw'])

    def test_unchecked_parts_block_only_a_clean_result(self):
        submit = lambda m, t: reply({'点评结论': '不适宜处方', '存在问题': '超量', '问题类别': ['剂量'], '干预建议': '',
                                     '_sources': {'存在问题': ['P1']}})
        # 需人工 parts are judged by the author's rules, not a coverage gap.
        manual = svc.organize(version(), dict(status='success', output_object=check_items(
            item('剂量', 'issue', '超量', [ROW_BASIS]), item('特殊人群', 'manual_required', '缺年龄'), status='partial')), call_model=submit)
        self.assertEqual((manual['state'], manual['reasons'], manual['notes']), ('done', [], []))
        found = svc.organize(version(), dict(status='success', output_object=check_items(
            item('剂量', 'issue', '超量', [ROW_BASIS]), item('疗程', 'not_checked', ''), status='partial')), call_model=submit)
        self.assertEqual(found['state'], 'done')
        self.assertEqual(found['notes'], ['有方面没查成，已查出的问题照常列出'])
        clean = svc.organize(version(), dict(status='success', output_object=check_items(
            item('剂量', 'no_concern', '剂量合适', [ROW_BASIS]), item('疗程', 'not_checked', ''), status='partial')),
            call_model=lambda m, t: reply({'点评结论': '合理', '存在问题': '', '问题类别': [], '干预建议': '', '_sources': {}}))
        self.assertEqual(clean['state'], 'manual_required')
        self.assertIn('有方面没查成，不能下没有问题的结论', clean['reasons'])

    def test_failed_run_is_not_arranged(self):
        failed = svc.organize(version(), dict(status='failed'), call_model=lambda *a: self.fail('no call'))
        self.assertEqual(failed['state'], 'not_checked')

    def test_length_never_accepts_an_apparently_complete_tool_submission(self):
        result=dict(status='success',output='保留的执行结果',output_object=check_items(item('合成项','issue','合成问题',[ROW_BASIS])))
        original=json.dumps(result['output_object'],sort_keys=True,ensure_ascii=False)
        calls=[]
        def model(messages,tools):
            calls.append(1)
            response=reply({'点评结论':'不适宜处方','存在问题':'合成问题','问题类别':['剂量'],
                '干预建议':'人工核对','_sources':{'存在问题':['P1']}})
            response['finish_reason']='length'
            return response
        arranged=svc.organize(version(),result,call_model=model)
        self.assertEqual(len(calls),2)
        self.assertEqual(arranged['state'],'manual_required')
        entry,=result['trace']['limit_hits']
        self.assertEqual((entry['phase'],entry['code'],entry['effective_value']),('organize','retry_cap',2))
        self.assertEqual(json.dumps(result['output_object'],sort_keys=True,ensure_ascii=False),original)

    def test_material_prefix_omission_stays_visible_after_successful_arrangement(self):
        basis={**ROW_BASIS,'value':'合成材料'*401}
        result=dict(status='success',output_object=check_items(item('合成项','issue','合成问题',[basis])))
        arranged=svc.organize(version(),result,call_model=lambda *a:reply({'点评结论':'不适宜处方',
            '存在问题':'合成问题','问题类别':['剂量'],'干预建议':'','_sources':{'存在问题':['P1']}}))
        self.assertEqual(arranged['state'],'done')
        entry,=result['trace']['limit_hits']
        self.assertEqual((entry['phase'],entry['effective_value'],entry['effect']),('organize',1500,'incomplete'))
        self.assertEqual(entry['unfinished'][0]['remaining'],len(basis['value'])-1500)

    def test_record_report_facts_carry_record_quotes(self):
        report = dict(facts=[dict(fact_id='f1', dimension='用药', assertion='雷贝拉唑10mg口服', record_evidence_status='verified',
                                  record_refs=[dict(excerpt='药品名称: 雷贝拉唑钠肠溶片', locator=dict(unit_id='u1'))])],
                      issues=[dict(problem='无适应证', fact_ids=['f1'], basis_refs=[KB_BASIS], evidence_floor_verdict='已核对依据')],
                      summary_notes=[], gaps=[], analysis_completion='completed')
        shape = dict(kind='sections', conclusion=dict(options=['合理', '不合理']),
                     sections=[dict(key='reason', title='理由', cited=True)])
        out = svc.organize(version(shape), dict(status='success', output_object=report), call_model=lambda m, t: reply(
            {'结论': '不合理', '理由': '无适应证使用雷贝拉唑', '_sources': {'理由': ['F1', 'B1']}}))
        self.assertEqual(out['state'], 'done')
        self.assertEqual(out['sections'], dict(reason='无适应证使用雷贝拉唑'))
        self.assertEqual(set(out['refs']), {'F1', 'R1', 'B1'})
        self.assertEqual(out['refs']['R1']['quote'], '药品名称: 雷贝拉唑钠肠溶片')

    def test_a_real_source_named_in_prose_is_kept_so_the_page_can_open_it(self):
        report = dict(facts=[dict(fact_id='f1', dimension='用药', assertion='雷贝拉唑10mg口服', record_evidence_status='verified',
                                  record_refs=[dict(excerpt='药品名称: 雷贝拉唑钠肠溶片', locator=dict(unit_id='u1'))])],
                      issues=[dict(problem='无适应证', fact_ids=['f1'], basis_refs=[KB_BASIS], evidence_floor_verdict='已核对依据')],
                      summary_notes=[], gaps=[], analysis_completion='completed')
        shape = dict(kind='sections', conclusion=dict(options=['合理', '不合理']),
                     sections=[dict(key='reason', title='理由', cited=True)])
        out = svc.organize(version(shape), dict(status='success', output_object=report), call_model=lambda m, t: reply(
            {'结论': '不合理', '理由': '按B1，F1显示无适应证；F9不存在', '_sources': {'理由': ['B1']}}))
        self.assertEqual(set(out['refs']), {'F1', 'R1', 'B1'})
        self.assertIn('F9', out['sections']['reason'])

    def test_lowercase_record_citations_keep_only_existing_canonical_sources(self):
        facts = [dict(fact_id='f1', assertion='年龄：42岁', raw_fields={'age': '42'}, record_evidence_status='verified'),
                 dict(fact_id='f2', dimension='项目', assertion='合成事实甲', record_evidence_status='verified',
                      record_refs=[dict(excerpt='合成原文甲', locator=dict(unit_id='u1'))]),
                 dict(fact_id='f3', dimension='项目', assertion='合成事实乙', record_evidence_status='verified',
                      record_refs=[dict(excerpt='合成原文乙', locator=dict(unit_id='u2'))])]
        report = dict(facts=facts,
                      issues=[dict(problem='合成问题', fact_ids=['f2'], basis_refs=[KB_BASIS], evidence_floor_verdict='已核对依据')],
                      summary_notes=[], gaps=[], analysis_completion='completed')
        shape = dict(kind='sections', conclusion=dict(options=['合理', '不合理']),
                     sections=[dict(key='reason', title='理由', cited=True), dict(key='extra', title='说明', cited=True)])
        _, catalog = svc.materials(dict(output_object=report))
        self.assertEqual({key: item['fact_id'] for key, item in catalog.sources.items() if key.startswith('F')},
                         {'F1': 'f2', 'F2': 'f3'})
        self.assertEqual(svc.prose_source_ids('维生素b1。[B12]、r2切除。', catalog.sources), set())
        self.assertEqual(svc.prose_source_ids('（见事实f2、f1）和【出处：b1】。', catalog.sources), {'F1', 'B1'})
        out = svc.organize(version(shape), dict(status='success', output_object=report), call_model=lambda m, t: reply(
            {'结论': '不合理', '理由': '见事实f2；（事实f1）', '说明': '另一段',
             '_sources': {'理由': ['b1', 'B1', 'f1'], '说明': ['f2']}}))
        self.assertEqual(set(out['refs']), {'F1', 'R1', 'B1'})
        self.assertEqual(out['refs']['F1']['fact_id'], 'f2')
        self.assertEqual(out['refs']['R1']['quote'], '合成原文甲')
        self.assertEqual(out['sources'], {'reason': ['B1'], 'extra': ['F1']})
        self.assertEqual(out['unverified'], ['reason'])

        report.update(issues=[], summary_notes=[dict(text='依据见事实f2。', fact_ids=['f2'])])
        clean = svc.organize(version(shape), dict(status='success', output_object=report), call_model=lambda m, t: reply(
            {'结论': '合理', '理由': '无可疑记录', '说明': ''}))
        self.assertEqual(clean['notes'], ['依据见事实f2。'])
        self.assertEqual(set(clean['refs']), {'F1', 'R1'})
        self.assertEqual(clean['refs']['F1']['fact_id'], 'f2')

    def test_record_report_keeps_the_platform_s_manual_marks_and_states_gaps_itself(self):
        fact = dict(fact_id='f1', dimension='用药', assertion='甲泼尼龙 8mg qd', record_evidence_status='verified',
                    record_refs=[dict(excerpt='注射用甲泼尼龙琥珀酸钠 8mg iv drip qd', locator=dict(unit_id='u1'))])
        issues = [dict(problem='未注明停药时间', fact_ids=['f1'], basis_refs=[KB_BASIS], evidence_floor_verdict='需人工'),
                  dict(problem='未见监测记录', fact_ids=['f1'], basis_refs=[KB_BASIS], evidence_floor_verdict='已核对依据')]
        report = dict(facts=[fact], issues=issues, analysis_completion='completed',
                      summary_notes=[dict(text='奥美拉唑已联用，符合要求', fact_ids=['f1'])],
                      gaps=[dict(code='coverage_incomplete', fact_ids=[]), dict(code='record_evidence_missing', fact_ids=['f1'])])
        shape = dict(kind='row', conclusion=dict(label='判断结论', options=['合理', '部分合理', '不合理']),
                     fields=[dict(key='f1', label='存在问题', type='cited_text')], show='problems_only')
        seen = {}

        def model(messages, tools):
            seen['system'], seen['user'] = messages[0]['content'], messages[1]['content']
            return reply({'判断结论': '部分合理', '存在问题': '1. 未注明停药时间（需人工核对）\n2. 未见监测记录', '_sources': {'存在问题': ['F1', 'B1']}})
        out = svc.organize(version(shape), dict(status='success', output_object=report), call_model=model)
        self.assertIn('附注（补充说明，不是问题）：奥美拉唑已联用', seen['user'])
        self.assertNotIn('coverage_incomplete', seen['user'])
        self.assertIn('（需人工核对）', seen['system'])
        # What the author confirmed in the shape wins over older prose about the layout.
        self.assertIn('作者写的输出要求与它不一致时', seen['system'])
        self.assertEqual((out['state'], out['conclusion']), ('done', '部分合理'))
        self.assertEqual(out['notes'], ['有方面没查成，已查出的问题照常列出', '没查全的地方：有材料没读全、病历缺少所需记载',
                                        '经平台核对需人工确认的问题（1 条）：1. 未注明停药时间'])
        # When every problem still waits for a person, no conclusion rests on checked evidence.
        pending = dict(report, issues=[issues[0]], gaps=[])
        out = svc.organize(version(shape), dict(status='success', output_object=pending), call_model=model)
        self.assertEqual((out['state'], out['conclusion']), ('manual_required', PENDING))
        self.assertIn('查出的问题都需人工确认，结论待人工判断', out['reasons'])
        # A record with nothing to check says so beside its clean conclusion.
        unused = dict(report, issues=[], gaps=[], summary_notes=[dict(text='本次住院未使用糖皮质激素，各检查项不适用', fact_ids=['f1'])])
        out = svc.organize(version(shape), dict(status='success', output_object=unused),
                           call_model=lambda m, t: reply({'判断结论': '合理', '存在问题': '', '_sources': {}}))
        self.assertEqual((out['state'], out['conclusion'], out['notes']), ('done', '合理', ['本次住院未使用糖皮质激素，各检查项不适用']))
        # A gap of any kind keeps a result with nothing found from reading as clean.
        uncertain = dict(report, issues=[], summary_notes=[], gaps=[dict(code='recognition_uncertain', fact_ids=['f1'])])
        out = svc.organize(version(shape), dict(status='success', output_object=uncertain),
                           call_model=lambda m, t: reply({'判断结论': '合理', '存在问题': '', '_sources': {}}))
        self.assertEqual(out['state'], 'manual_required')
        self.assertIn('没查全的地方：有内容识别不确定', out['notes'])
        # Which problems wait for a person does not depend on the model writing the mark: the platform lists them.
        unmarked = svc.organize(version(shape), dict(status='success', output_object=report), call_model=lambda m, t: reply(
            {'判断结论': '部分合理', '存在问题': '1. 未注明停药时间\n2. 未见监测记录', '_sources': {'存在问题': ['F1', 'B1']}}))
        self.assertIn('经平台核对需人工确认的问题（1 条）：1. 未注明停药时间', unmarked['notes'])
        # Without a conclusion item the result still waits for a person when every problem does.
        bare = dict(kind='sections', sections=[dict(key='problems', title='存在问题', cited=True)])
        out = svc.organize(version(bare), dict(status='success', output_object=pending), call_model=lambda m, t: reply(
            {'存在问题': '未注明停药时间（需人工核对）', '_sources': {'存在问题': ['F1', 'B1']}}))
        self.assertEqual(out['state'], 'manual_required')
        # Nothing found with material left unread is not a clean result.
        clean = dict(report, issues=[], summary_notes=[])
        out = svc.organize(version(shape), dict(status='success', output_object=clean),
                           call_model=lambda m, t: reply({'判断结论': '合理', '存在问题': '', '_sources': {}}))
        self.assertEqual(out['state'], 'manual_required')
        self.assertIn('有方面没查成，不能下没有问题的结论', out['reasons'])

    def test_text_output_markers_become_citable_ids(self):
        shape = dict(kind='sections', sections=[dict(key='letter', title='申诉理由', cited=True)])
        seen = {}

        def model(messages, tools):
            seen['user'] = messages[1]['content']
            return reply({'申诉理由': '已行胃镜检查', '_sources': {'申诉理由': ['S1']}})
        out = svc.organize(version(shape), dict(status='success', output='已行胃镜[[source:r_ab12]]。',
            knowledge_grounding={'sources': [dict(source_ref='r_ab12', document_name='资料.pdf', page_no=1, excerpt='已行胃镜')]}), call_model=model)
        self.assertIn('已行胃镜[S1]', seen['user'])
        self.assertEqual(out['refs']['S1']['source_ref'], 'r_ab12')
        self.assertEqual(out['state'], 'done')

    def test_text_audited_by_the_evidence_floor_is_organized_as_text_and_keeps_its_verdict(self):
        shape = dict(kind='sections', sections=[dict(key='letter', title='申诉理由', cited=True)])
        grounding = dict(sources=[dict(source_ref='r_ab12', document_name='诊疗规范.pdf', page_no=7, excerpt='胃镜检查适用于……')])
        audited = dict(schema_version='evidence_floor/v1', findings=[dict(verdict='需人工')], needs_manual=True)
        clean = dict(audited, findings=[], needs_manual=False)
        answer = lambda m, t: reply({'申诉理由': '已行胃镜检查', '_sources': {'申诉理由': ['S1']}})
        # One valid source cannot vouch for a paragraph the platform already marked as needing a person.
        marked = svc.organize(version(shape), dict(status='success', output='【需人工】已行胃镜[[source:r_ab12]]。另有未核实判断。',
                              output_object=audited, knowledge_grounding=grounding), call_model=answer)
        self.assertEqual((marked['state'], marked['sections']), ('manual_required', dict(letter='已行胃镜检查')))
        self.assertIn('原文里有判断没有可核对的出处，平台已标“需人工”', marked['reasons'])
        passed = svc.organize(version(shape), dict(status='success', output='已行胃镜[[source:r_ab12]]。', output_object=clean,
                              knowledge_grounding=grounding), call_model=answer)
        self.assertEqual(passed['state'], 'done')
        self.assertEqual({k: passed['refs']['S1'][k] for k in ('document_name', 'page_no', 'quote')},
                         dict(document_name='诊疗规范.pdf', page_no=7, quote='胃镜检查适用于……'))
        other = svc.organize(version(shape), dict(status='success', output='x', output_object=dict(schema_version='other')),
                             call_model=lambda m, t: self.fail('an unknown object is not organized'))
        self.assertEqual(other['state'], 'manual_required')

    def test_a_result_written_only_as_choices_counts_as_written(self):
        shape = dict(kind='row', conclusion=dict(label='点评结论', options=['合理', '不适宜处方']),
                     fields=[dict(key='kinds', label='问题类别', type='choice', options=['剂量', '疗程'], multi=True)])
        result = dict(status='success', output_object=check_items(item('剂量', 'issue', '超量', [ROW_BASIS])))
        out = svc.organize(version(shape), result, call_model=lambda m, t: reply({'点评结论': '不适宜处方', '问题类别': ['剂量'], '_sources': {}}))
        self.assertEqual((out['state'], out['values']), ('done', dict(kinds=['剂量'])))

    def test_unknown_or_missing_sources_and_unwritten_problems_are_manual(self):
        result = dict(status='success', output_object=check_items(item('剂量', 'issue', '超量', [ROW_BASIS, KB_BASIS])))
        bad = svc.organize(version(), result, call_model=lambda m, t: reply({'点评结论': '不适宜处方', '存在问题': '超量',
            '问题类别': ['剂量'], '干预建议': '', '_sources': {'存在问题': ['B1', 'B999']}}))
        self.assertEqual((bad['state'], bad['unverified']), ('manual_required', ['problems']))
        empty = svc.organize(version(), result, call_model=lambda m, t: reply({'点评结论': '合理', '存在问题': '',
            '问题类别': [], '干预建议': '', '_sources': {}}))
        self.assertEqual(empty['state'], 'manual_required')
        self.assertIn('记录里查出了问题，结果里却没有写', empty['reasons'])

    def test_only_issued_citations_are_stripped_from_prose(self):
        issued = {'P1': {}, 'B1': {}, 'B2': {}}
        self.assertEqual(svc._prose('维生素（B12）不足；用量偏大（依据：P1、B1）', issued), '维生素（B12）不足；用量偏大')
        self.assertEqual(svc._prose('分类[S1]照旧，另见（B1、B2）', issued), '分类[S1]照旧，另见')

    def test_with_nothing_citable_the_model_is_told_so_and_a_bare_placeholder_is_dropped(self):
        shape = dict(kind='sections', sections=[dict(key='letter', title='申诉理由', cited=True)])
        seen = []
        out = svc.organize(version(shape), dict(status='success', output='剂量偏高，静脉疗程过长。'),
                           call_model=lambda m, t: seen.append(m[0]['content']) or reply(
                               {'申诉理由': '剂量偏高。[依据出处]\n疗程过长（依据：指导原则）', '_sources': {}}))
        self.assertNotIn('必须注明出处编号', seen[0])
        self.assertIn('本次材料里没有可核对的出处编号', seen[0])
        # Only the empty placeholder goes; a bracket that names its basis is prose and stays, still unverified.
        self.assertEqual((out['state'], out['sections']), ('manual_required', dict(letter='剂量偏高。\n疗程过长（依据：指导原则）')))
        self.assertEqual(svc._prose('偏高【出处】，另见（来源）', {}), '偏高，另见')
        # A placeholder alone still claimed a citation nobody can check: the result stays with a person.
        bare = svc.organize(version(shape), dict(status='success', output='剂量偏高。'),
                            call_model=lambda m, t: reply({'申诉理由': '[依据出处]', '_sources': {}}))
        self.assertEqual((bare['state'], bare['sections'], bare['unverified']), ('manual_required', dict(letter=''), ['letter']))
        row = dict(kind='row', conclusion=dict(label='结论', options=['合理', '不合理']),
                   fields=[dict(key='why', label='理由', type='cited_text', options=[], multi=False, allow_empty=True)])
        field = svc.organize(version(row), dict(status='success', output='剂量偏高。'),
                             call_model=lambda m, t: reply({'结论': '不合理', '理由': '[依据出处]', '_sources': {}}))
        self.assertEqual((field['state'], field['values'], field['unverified']), ('manual_required', dict(why=''), ['why']))
        # Even with a real source listed, a placeholder alone wrote nothing that source could back.
        grounding = dict(sources=[dict(source_ref='r_ab12', document_name='诊疗规范.pdf', page_no=7, excerpt='胃镜检查适用于……')])
        listed = svc.organize(version(shape), dict(status='success', output='已行胃镜[[source:r_ab12]]。', knowledge_grounding=grounding),
                              call_model=lambda m, t: reply({'申诉理由': '[依据出处]', '_sources': {'申诉理由': ['S1']}}))
        self.assertEqual((listed['state'], listed['unverified']), ('manual_required', ['letter']))
        kept = svc.organize(version(shape), dict(status='success', output='已行胃镜[[source:r_ab12]]。', knowledge_grounding=grounding),
                            call_model=lambda m, t: reply({'申诉理由': '已行胃镜检查[依据出处]', '_sources': {'申诉理由': ['S1']}}))
        self.assertEqual((kept['state'], kept['sections']), ('done', dict(letter='已行胃镜检查')))

    def test_unknown_result_shape_is_manual_not_dropped(self):
        out = svc.organize(version(), dict(status='success', output_object=dict(kind='check_runner_report')),
                           call_model=lambda *a: self.fail('no call'))
        self.assertEqual(out['state'], 'manual_required')

    def test_unadopted_item_prose_never_reaches_the_author_sections(self):
        shape = dict(kind='sections', sections=[dict(key='report', title='本次结果')])
        valid = {**item('合成方面甲', 'issue', '发现合法问题', [KB_BASIS]), 'adoption_status': 'adopted'}
        rejected = dict(item('合成方面乙', 'not_checked', '未完成'), adoption_status='rejected',
                        reason='硬拦理由样本', recommendation='硬拦建议样本',
                        rejected_citations=[dict(code='source_ref_unknown_or_unsent', claim={'quote': '硬拦出处样本'})])
        withheld = dict(item('合成方面丙', 'not_checked', '未完成'), adoption_status='not_adopted',
                        raw_answer=dict(reason='未采纳原理由样本'), reason='未采纳理由样本', recommendation='未采纳建议样本')
        result = dict(status='success', output_object=check_items(valid, rejected, withheld))
        stored = deepcopy(result)

        def model(messages, _):
            text = messages[1]['content']
            self.assertIn('发现合法问题', text)
            self.assertIn('建议合成方面甲', text)
            self.assertIn('合成方面乙｜未完成｜原因：', text)
            self.assertIn('合成方面丙｜未完成｜原因：', text)
            self.assertNotRegex(text, r'硬拦(?:理由|建议|出处)样本|未采纳(?:原理由|理由|建议)样本')
            return reply({'本次结果': '发现合法问题，另有未完成项。', '_sources': {}})

        from app.services.skill_result_view_service import author_view
        view = author_view(svc.organize(version(shape), result, call_model=model))
        self.assertEqual(view['sections'][0]['text'], '发现合法问题，另有未完成项。')
        self.assertEqual(result['output_object'], stored['output_object'])

    def test_record_author_shape_receives_gap_instead_of_blocked_issue_or_clear_claim(self):
        report = dict(analysis_completion='completed', facts=[], issues=[{
            'record_evidence_status': 'blocked', 'problem': '硬拦问题原文',
            'reasoning': '硬拦理由原文', 'recommendation': '硬拦建议原文',
        }])
        shape = dict(kind='sections', sections=[dict(key='report', title='本次结果')])

        def model(messages, _):
            text = messages[1]['content']
            self.assertNotIn('硬拦', text)
            self.assertNotIn('记录里没有发现问题', text)
            return reply({'本次结果': '需要人工复核。', '_sources': {}})

        arranged = svc.organize(version(shape), dict(status='success', output_object=report), call_model=model)
        self.assertEqual(arranged['state'], 'manual_required')
        self.assertIn('部分问题未通过原文核对，请人工复核。', arranged['notes'])



class BoundedOrganizeTests(unittest.TestCase):
    """The arrangement step at a run's end: its own time budget, and no model call once cancel is asked."""

    def test_saved_author_sections_use_clean_text_and_keep_adopted_source(self):
        from contextlib import nullcontext
        from unittest.mock import MagicMock, patch
        from app.services import general_task_service as runs
        from app.services.common_result_exit_service import seal_submission, verify_submission
        from app.services.skill_result_view_service import author_view

        shape = dict(kind='sections', sections=[dict(key='letter', title='申诉理由', cited=True)])
        legitimate = '合成业务材料已核对'
        diagnostic = '调用工具：search_skill_kb · retrieval_deadline_exceeded'
        trace = {'steps': [dict(tool='search_skill_kb', result_preview=dict(
            ok=False, error='知识库检索超时，请稍后重新提问。', error_code='retrieval_deadline_exceeded'))]}
        kb_basis = dict(kind='kb', **KB_BASIS)
        floor = dict(schema_version='evidence_floor/v1',
                     findings=[dict(conclusion=diagnostic, basis=[kb_basis])],
                     original_output=diagnostic, needs_manual=False)
        result = seal_submission(dict(status='success', output=f'{legitimate}。\n{diagnostic}\n',
                                      output_object=floor, trace=trace),
                                 run_id='run-1', version={'skill_version_id': 'v1'})

        def model(messages, _, **kwargs):
            self.assertFalse(kwargs['should_stop']())
            text = messages[1]['content']
            self.assertIn(legitimate, text)
            self.assertIn('指导原则.pdf', text)
            self.assertNotIn('调用工具', text)
            self.assertNotIn('retrieval_deadline_exceeded', text)
            return reply({'申诉理由': legitimate, '_sources': {'申诉理由': ['B1']}})

        with patch.object(runs, '_call_llm_with_tools', side_effect=model), \
                patch.object(runs, 'get_conn', return_value=nullcontext(MagicMock())), \
                patch.object(runs, 'fetch_one', return_value=None):
            arranged = json.loads(runs._author_result_json(version(shape), result, run_id='run-1'))
        view = author_view(arranged)
        self.assertEqual(view['sections'][0]['text'], legitimate)
        self.assertEqual(view['refs']['B1']['quote'], KB_BASIS['excerpt'])
        self.assertNotIn(diagnostic, json.dumps(view, ensure_ascii=False))
        self.assertTrue(verify_submission(result, run_id='run-1', version_id='v1'))

    def run_hook(self, *, cancel=None, seconds=None, parent_left=None, run_parent_left=None):
        from contextlib import nullcontext
        from datetime import datetime, timedelta, timezone
        from unittest.mock import MagicMock, patch
        from app.services import general_task_service as runs
        calls = []

        def model(messages, tools, **kwargs):
            # The cancel check is asked while the database stub is still in place.
            calls.append(dict(kwargs, stopped=kwargs['should_stop']()))
            return reply({'点评结论': '合理', '存在问题': '', '问题类别': [], '干预建议': '', '_sources': {}})
        result = dict(status='success', output_object=check_items(item('剂量', 'no_concern', '未见问题')))
        skill, limits = version(), None
        if parent_left is not None:  # frozen on the version, as for a batch object
            at = datetime.now(timezone.utc) + timedelta(seconds=parent_left)
            skill['_runtime_limits'] = dict(parent_deadline_at=at.isoformat())
        if run_parent_left is not None:  # only on this run's snapshot, as for an agent's call
            at = datetime.now(timezone.utc) + timedelta(seconds=run_parent_left)
            limits = dict(parent_deadline_at=at.isoformat())
        with patch.object(runs, '_call_llm_with_tools', side_effect=model), \
                patch.object(runs, 'get_conn', return_value=nullcontext(MagicMock())), \
                patch.object(runs, 'fetch_one', return_value=dict(cancel_requested_at=cancel)), \
                patch.object(runs, 'AUTHOR_RESULT_SECONDS', seconds or runs.AUTHOR_RESULT_SECONDS):
            out = json.loads(runs._author_result_json(skill, result, run_id='run-1', limits=limits))
        return out, calls

    def test_each_call_is_bound_to_the_arrangement_deadline_and_the_cancel_check(self):
        import time
        out, calls = self.run_hook()
        self.assertEqual(out['state'], 'done')
        self.assertEqual(len(calls), 1)
        # Room for one full-length answer: a 12-field shape took 62 s and was cut off at 60.
        self.assertGreater(calls[0]['deadline'] - time.monotonic(), 120)
        self.assertLessEqual(calls[0]['deadline'] - time.monotonic(), 300)
        self.assertIs(calls[0]['stopped'], False)
        _, within_parent = self.run_hook(parent_left=30)
        self.assertLessEqual(within_parent[0]['deadline'] - time.monotonic(), 30)

    def test_cancel_or_no_time_left_stops_the_model_and_keeps_a_manual_result(self):
        for case in (dict(cancel='2026-10-24T00:00:00Z'), dict(seconds=5), dict(parent_left=5), dict(run_parent_left=-5)):
            with self.subTest(case=case):
                out, calls = self.run_hook(**case)
                self.assertEqual((calls, out['state']), ([], 'manual_required'))
                # Pages open the run's original record for a result that could not be arranged.
                from app.services.skill_result_view_service import author_view
                self.assertIs(author_view(out)['organized'], False)



class NoConclusionWithoutEvidenceTests(unittest.TestCase):
    """A question-scoped record report must not get a conclusion it cannot trace (any task type)."""
    SHAPE = dict(kind='sections', conclusion=dict(options=['是', '否']), sections=[dict(key='reason', title='理由', cited=True)])
    OBJECTS = (('用药', '药品名称: 雷贝拉唑钠肠溶片'), ('收费', '项目名称: 静脉输液 数量: 3'), ('检验', '血红蛋白 85 g/L'))

    def report(self, dimension, excerpt, *, verified=True, degraded=False, interrupted=False, facts=True, no_result=False):
        fact = dict(fact_id='f1', dimension=dimension, assertion=excerpt, record_evidence_status='verified' if verified else 'blocked',
                    record_refs=[dict(excerpt=excerpt, locator=dict(unit_id='u1'))] if verified else [])
        report = dict(encounter_ref=dict(encounter_id='e1', version_id='v1'), facts=[fact] if facts else [], issues=[],
                      summary_notes=[], gaps=[], analysis_completion='completed',
                      material_coverage=dict(question_scoped=True, interrupted=interrupted))
        if no_result:
            from app.services.check_result_completion import NO_VERIFIABLE_RESULT
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], detail=NO_VERIFIABLE_RESULT))
        if degraded:
            report['report_degradation'] = dict(reason='report_format_invalid', detail='报告格式不合格，未完成检查，需人工复核')
        return report

    def organize(self, report):
        return svc.organize(version(self.SHAPE), dict(status='success', output_object=report),
                            call_model=lambda m, t: reply({'结论': '是', '理由': '有依据', '_sources': {'理由': ['F1']}}))

    def test_degraded_report_gets_no_conclusion_for_every_object_type(self):
        for dimension, excerpt in self.OBJECTS:
            with self.subTest(dimension):
                out = svc.organize(version(self.SHAPE), dict(status='success', output_object=self.report(
                    dimension, excerpt, degraded=True, interrupted=True)), call_model=lambda *a: self.fail('no call'))
                self.assertEqual((out['state'], out['organized'], out['conclusion'], out['sections']),
                                 ('not_checked', False, None, {}))
                self.assertEqual(out['reasons'], ['这次没能生成结果，请稍后重新运行'])

    def test_zero_verified_facts_without_a_verifiable_result_gets_no_conclusion(self):
        for dimension, excerpt in self.OBJECTS:
            with self.subTest(dimension):
                for report in (self.report(dimension, excerpt, verified=False, interrupted=True, no_result=True),
                               self.report(dimension, excerpt, facts=False, interrupted=True, no_result=True)):
                    out = svc.organize(version(self.SHAPE), dict(status='success', output_object=report),
                                       call_model=lambda *a: self.fail('no call'))
                    self.assertEqual((out['state'], out['conclusion'], out['sections']), ('not_checked', None, {}))

    def test_verified_result_and_host_confirmed_absence_keep_their_conclusion(self):
        for dimension, excerpt in self.OBJECTS:
            with self.subTest(dimension):
                # Verified facts, not degraded: the only change must be none at all.
                out = self.organize(self.report(dimension, excerpt))
                self.assertEqual((out['state'], out['conclusion'], out['sections']), ('done', '是', dict(reason='有依据')))
                # No fact, but a host-confirmed "not recorded" search, even on a run cut short by budget.
                for interrupted in (False, True):
                    out = self.organize(self.report(dimension, excerpt, facts=False, interrupted=interrupted))
                    self.assertEqual(out['conclusion'], '是')

    def test_failed_run_says_it_in_plain_words(self):
        out = svc.organize(version(self.SHAPE), dict(status='failed'), call_model=lambda *a: self.fail('no call'))
        self.assertEqual(out['reasons'], ['这次没能生成结果，请稍后重新运行'])


if __name__ == '__main__':
    unittest.main()
