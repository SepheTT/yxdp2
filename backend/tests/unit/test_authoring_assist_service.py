from tests.support import test_env  # noqa: F401

import json
import unittest
from unittest.mock import patch

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_assist_service as assist

FORM = AuthoringFormInput(name='激素抽查', purpose='每月抽查住院病历里的糖皮质激素使用。',
                          checks='看适应证、剂量、疗程是否合理。', output='给每份病历一个结论。',
                          basis='依据《糖皮质激素类药物临床应用指导原则（2023年版）》和本院激素管理规定。')
WRITTEN = {k: dict(status=s, quote=q) for k, s, q in (
    ('判断标准', '部分写了', '看适应证、剂量、疗程是否合理'), ('结论选项', '没写', ''),
    ('结果样子', '写了', '每份病历一个结论'), ('依据资料', '写了', '本院激素管理规定'), ('需要的数据', '写了', '不存在的原文'))}


class FakeClient:
    def __init__(self, *outputs):
        self.outputs, self.contexts = list(outputs), []

    def call_structured_exact(self, **kwargs):
        self.contexts.append(kwargs['context'])
        value = self.outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        return value, {}


def review_output(**extra):
    return {**dict(job=dict(what='抽查激素', object='单个病人病历'), split=dict(needed=False, parts=[]), written=WRITTEN,
                issues=[dict(kind='前后矛盾', quote='看适应证', quote2='给每份病历一个结论', problem='p', suggestion='建议…，请确认'),
                        dict(kind='复制残留', quote='原文里没有这句', problem='p', suggestion='s'),
                        dict(kind='前后矛盾', quote='看适应证', problem='只有一处', suggestion='s')],
                questions=[dict(gap='结论选项', question='结论有哪几种？', why='不定会乱', suggestion='结论分合理、不合理'),
                           dict(gap='结果样子', question='结果要哪些列？', why='已写还问'),
                           dict(gap='判断标准', question='剂量按什么判？', why='w')],
                documents=['《糖皮质激素类药物临床应用指导原则（2023年版）》', '本院激素管理规定', '药品说明书库', '药物相互作用库']), **extra}


class ReviewTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(assist.sessions, '_assert_route_stable', return_value=object())
        patcher.start()
        self.addCleanup(patcher.stop)
        library = patch('app.services.library_file_service.list_library_files', side_effect=self.library)
        library.start()
        self.addCleanup(library.stop)
        self.rows = [dict(file_id=f['file_id'], original_name=f['original_name'], searchable=f['is_searchable'])
                     for f in self.library(None, q='')['items']]
        for target, value in (('app.core.database.fetch_all', dict(side_effect=lambda *a, **k: self.rows)),
                              ('app.services.general_authoring_service.bindable_file_where', dict(return_value=('true', [])))):
            patcher = patch(target, **value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def library(conn, *, q, **kwargs):
        files = [dict(file_id='f1', original_name='糖皮质激素类药物临床应用指导原则(2023年版).pdf', is_searchable=True),
                 dict(file_id='f2', original_name='糖皮质激素类药物临床应用指导原则(2011年版).pdf', is_searchable=True)]
        return dict(items=[f for f in files if q in f['original_name']])

    def test_review_keeps_only_grounded_issues_and_unwritten_questions(self):
        client = FakeClient(review_output())
        out = assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual(out['status'], 'done')
        self.assertEqual([i['id'] for i in out['issues']], ['issue_1'])
        # 结论选项 / 结果样子 are left to step ③, which confirms them on the result's look.
        self.assertEqual([(q['gap'], q['section']) for q in out['questions']], [('判断标准', 'checks')])
        self.assertTrue(out['written']['判断标准']['verified'])
        self.assertEqual((out['written']['需要的数据']['verified'], out['written']['需要的数据']['quote']), (False, ''))
        self.assertEqual(client.contexts[0]['object_type'], 'skill_requirement_review')
        self.assertIn('一次最多 300 个对象', client.contexts[0]['platform_capability'])

    def test_review_receives_package_options_chapters_and_input_provenance(self):
        import json
        from pathlib import Path
        from app.schemas.decision import Decision
        rules = json.loads((Path(__file__).parents[1] / 'fixtures/decision_rules/economy_ratio.json').read_text())
        rules['inputs'][0].update(source='user_field', binding='cost', group='费用资料')
        rules['inputs'][1].update(source='material', group='费用资料')
        rules['calculations'][0]['group'] = '经济性'
        form = FORM.model_copy(update={'decision': Decision.model_validate(rules)})
        before = form.model_dump()
        client = FakeClient(review_output())
        out = assist.review_requirement(object(), form, user_id='u', is_admin=False, llm_client=client)
        summary = client.contexts[0]['rule_package_summary']
        self.assertEqual(summary['conclusion']['options'], rules['conclusion']['options'])
        self.assertEqual(summary['chapters'][0]['label'], '费用资料')
        self.assertEqual([n['label'] for n in summary['chapters'][0]['items']], ['最低治疗费用', '评价药品治疗费用'])
        self.assertEqual(summary['chapters'][1]['items'][0]['label'], '经济性得分')
        self.assertEqual([n['id'] for n in summary['user_fields']], ['lowest_cost'])
        self.assertEqual(summary['user_fields'][0]['instruction'], rules['inputs'][0]['instruction'])
        self.assertEqual(summary['inputs'][1]['source'], 'material')
        self.assertIn('不要再询问推荐建议如何分级', client.contexts[0]['instruction'])
        self.assertIn('不要建议作者每次上传规则包', client.contexts[0]['instruction'])
        self.assertTrue(out['written']['结论选项']['verified'])
        self.assertEqual(out['written']['结论选项']['quote'], '达到满分、未达满分')
        self.assertEqual(form.model_dump(), before)

    def test_plain_requirement_does_not_invent_a_rule_package(self):
        client = FakeClient(review_output())
        assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=client)
        self.assertNotIn('rule_package_summary', client.contexts[0])

    def test_named_documents_match_only_the_same_edition(self):
        out = assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=FakeClient(review_output()))
        docs = {d['name']: d for d in out['documents']}
        guide = docs['糖皮质激素类药物临床应用指导原则（2023年版）']
        self.assertEqual((guide['status'], [c['file_id'] for c in guide['candidates']]), ('matched', ['f1']))
        self.assertEqual(docs['本院激素管理规定']['status'], 'missing')
        self.assertEqual(set(docs), {'糖皮质激素类药物临床应用指导原则（2023年版）', '本院激素管理规定'})

    def test_unselected_search_candidates_do_not_remove_missing_source_warnings(self):
        issues = [dict(kind='引用了没给出的内容', quote='糖皮质激素类药物临床应用指导原则',
                       problem='这份指南并未上传到知识库，平台检索不到', suggestion='s'),
                  dict(kind='引用了没给出的内容', quote='本院激素管理规定', problem='没有给出', suggestion='s'),
                  dict(kind='引用了没给出的内容', quote='每份病历一个结论', problem='结果模板没给出', suggestion='s')]
        client = FakeClient(review_output(issues=issues))
        out = assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual([i['quote'] for i in out['issues']],
                         ['糖皮质激素类药物临床应用指导原则', '本院激素管理规定', '每份病历一个结论'])
        self.assertIn('以平台查资料库的结果为准', client.contexts[0]['instruction'])

    def test_the_model_is_told_what_the_library_holds_for_the_named_documents(self):
        self.rows = [dict(file_id='g', original_name='中国医疗机构药品评价与遴选快速指南(第三版)_赵志刚.pdf', searchable=True),
                     dict(file_id='p', original_name='PPI.pdf', searchable=True),
                     dict(file_id='r', original_name='本院抗菌药物分级管理规定.docx', searchable=False)]
        form = AuthoringFormInput(name='遴选', purpose='同适应症药品横向对比。', output='评分总表。',
                                  checks='严格按照中国医疗机构药品评价与遴选快速指南（第三版）赵志刚 进行量化打分，PPI 另看。',
                                  basis='本院抗菌药物分级管理规定、《国家医保目录2025年》')
        client = FakeClient(review_output())
        assist.review_requirement(object(), form, user_id='u', is_admin=False, llm_client=client)
        # Found from the library side without 《》; a title as short as “PPI” names nothing; a quoted title
        # the library lacks is still reported.
        self.assertEqual(client.contexts[0]['library_documents'], [
            dict(name='中国医疗机构药品评价与遴选快速指南(第三版)_赵志刚.pdf', status='资料库已有，可检索'),
            dict(name='本院抗菌药物分级管理规定.docx', status='资料库已有，尚未完成索引'),
            dict(name='国家医保目录2025年', status='资料库里没有')])

    def test_selected_origin_is_visible_without_erasing_a_missing_appendix(self):
        title = '糖皮质激素类药物临床应用指导原则(2023年版).pdf'
        self.rows = [dict(file_id='f1', original_name=title, searchable=True)]
        form = FORM.model_copy(update={'basis_file_ids': ['f1']})
        quote = '糖皮质激素类药物临床应用指导原则（2023年版）'
        client = FakeClient(review_output(issues=[
            dict(kind='引用了没给出的内容', quote=quote, problem='未提供指南全文供检索'),
            dict(kind='引用了没给出的内容', quote=quote, problem='指定附表尚未核实'),
        ]))
        result = assist.review_requirement(object(), form, user_id='u', is_admin=False, llm_client=client)
        self.assertIn(dict(name=title, status='资料库已有，可检索', selected=True, searchable=True, read=False),
                      client.contexts[0]['library_documents'])
        candidates = [c for doc in result['documents'] for c in doc['candidates']]
        self.assertTrue(any(c['file_id'] == 'f1' and c['selected'] and c['searchable'] for c in candidates))
        self.assertEqual([item['problem'] for item in result['issues']], ['未提供指南全文供检索', '指定附表尚未核实'])

    def test_selecting_one_edition_does_not_hide_a_missing_other_edition(self):
        self.rows = [dict(file_id='f1', original_name='项目检查管理指南.pdf', searchable=True)]
        requested = '项目检查管理指南'
        form = FORM.model_copy(update={'basis': '依据《项目检查管理指南_2025年版》。', 'basis_file_ids': ['f1']})
        client = FakeClient(review_output(issues=[
            dict(kind='引用了没给出的内容', quote=requested, problem='未提供指南全文供检索'),
            dict(kind='引用了没给出的内容', quote=requested, problem='2025年版及指定附表尚未核实'),
        ]))
        result = assist.review_requirement(object(), form, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual([item['problem'] for item in result['issues']],
                         ['未提供指南全文供检索', '2025年版及指定附表尚未核实'])

    def test_a_quoted_title_found_from_the_library_side_is_listed_once(self):
        client = FakeClient(review_output())
        assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual(client.contexts[0]['library_documents'], [
            dict(name='糖皮质激素类药物临床应用指导原则(2023年版).pdf', status='资料库已有，可检索')])

    def test_format_failure_retries_once_then_reports_without_blocking(self):
        client = FakeClient(json.JSONDecodeError('bad json', '{', 1), json.JSONDecodeError('still bad', '{', 1))
        out = assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual(out['status'], 'failed')
        self.assertIn('bad json', client.contexts[1]['previous_format_error'])


class ShapeTests(unittest.TestCase):
    def test_one_material_lists_its_items_in_a_section_and_keeps_every_other_section(self):
        # A medication guide: a row per drug is part of the one guide, not one row per object.
        definition = dict(tables=[dict(title='药物清单总览', row_unit='一种药', columns=[
            dict(name='药名', example='阿托伐他汀钙片'), dict(name='什么时候吃', example='每晚睡前')])],
            sections=[dict(title='需要特别注意的药物', example='华法林：……'), dict(title='免责声明')])
        shape, notes = assist.shape_from_definition(definition, one_object=True)
        self.assertEqual(shape.kind, 'sections')
        self.assertEqual(shape.show, 'all')
        self.assertEqual([x.title for x in shape.sections], ['药物清单总览', '需要特别注意的药物', '免责声明'])
        self.assertEqual(notes, [])
        # A batch keeps one row per object.
        shape, _ = assist.shape_from_definition(definition)
        self.assertEqual(shape.kind, 'row')

    def test_batch_table_becomes_a_row_shape_with_its_conclusion(self):
        shape, notes = assist.shape_from_definition(dict(tables=[dict(title='点评表', row_unit='一张处方', columns=[
            dict(name='点评结论', options=['合理', '不适宜处方', '超常处方', '待人工判断']),
            dict(name='存在问题'), dict(name='问题类别', options=['剂量', '疗程'], multi=True), dict(name='截图')])]))
        self.assertEqual(shape.kind, 'row')
        self.assertEqual(shape.conclusion.options, ['合理', '不适宜处方', '超常处方'])
        self.assertEqual([(f.label, f.type, f.multi) for f in shape.fields],
                         [('存在问题', 'cited_text', False), ('问题类别', 'choice', True)])
        self.assertEqual(notes, [])

    def test_single_material_with_sections_becomes_a_document(self):
        shape, _ = assist.shape_from_definition(dict(
            tables=[dict(title='结论', row_unit='本份材料', columns=[dict(name='申诉结论', options=['成立', '不成立'])])],
            sections=[dict(title='申诉理由'), dict(title='附件说明')]))
        self.assertEqual(shape.kind, 'sections')
        self.assertEqual(shape.show, 'all')
        self.assertEqual(shape.conclusion.label, '申诉结论')
        self.assertEqual([s.title for s in shape.sections], ['申诉理由', '附件说明'])

    def test_batch_with_sections_folds_them_into_columns_and_says_so(self):
        shape, notes = assist.shape_from_definition(dict(
            tables=[dict(title='表', row_unit='一份病历', columns=[dict(name='结论', options=['合理', '不合理'])])],
            sections=[dict(title='分析')]))
        self.assertEqual((shape.kind, [f.label for f in shape.fields]), ('row', ['分析']))
        self.assertTrue(notes)


    def test_a_check_per_row_table_keeps_its_verdict_and_folds_the_checks_into_problems(self):
        # The proposal behind the glucocorticoid draft: one check per row, plus a section restating the conclusion.
        shape, notes = assist.shape_from_definition(dict(
            tables=[dict(title='合理性判定表', row_unit='本份材料', columns=[
                dict(name='检查项'), dict(name='结论', options=['合理', '部分合理', '不合理'], example='部分合理'),
                dict(name='理由')])],
            sections=[dict(title='点评结论'), dict(title='改进方案及用药建议', example='冲击结束后逐步减量。')]))
        self.assertEqual((shape.kind, shape.conclusion.label, shape.conclusion.options), ('sections', '结论', ['合理', '部分合理', '不合理']))
        self.assertEqual([(s.title, s.cited) for s in shape.sections], [('存在问题', True), ('改进方案及用药建议', True)])
        self.assertEqual(notes, [])

    def test_ordinary_columns_and_changes_are_never_folded(self):
        # A business column called “项目” with a reason is not a per-check list.
        shape, _ = assist.shape_from_definition(dict(tables=[dict(title='费用', row_unit='一张处方', columns=[
            dict(name='结论', options=['合理', '不合理']), dict(name='项目', options=['门诊', '住院']), dict(name='理由')])]))
        self.assertEqual([f.label for f in shape.fields], ['项目', '理由'])
        # Each check as its own column with a verdict, as an author may ask, stays as written.
        shape, _ = assist.shape_from_definition(dict(tables=[dict(title='点评', row_unit='本份材料', columns=[
            dict(name='结论', options=['合理', '不合理']), dict(name='适应证', options=['合理', '不合理']), dict(name='剂量', options=['合理', '不合理'])])]))
        self.assertEqual([f.label for f in shape.fields], ['适应证', '剂量'])
        # A change of an existing shape keeps the author's own items.
        shape, _ = assist.shape_from_definition(dict(tables=[dict(title='点评', row_unit='本份材料', columns=[
            dict(name='结论', options=['合理', '不合理'], conclusion=True), dict(name='检查项'), dict(name='理由')])]), marked=True)
        self.assertEqual([f.label for f in shape.fields], ['检查项', '理由'])

    def test_a_check_list_without_a_verdict_column_is_left_as_written(self):
        for name in ('检查项', '评价项'):
            with self.subTest(name=name):
                shape, _ = assist.shape_from_definition(dict(tables=[dict(title='点评', row_unit='本份材料', columns=[
                    dict(name=name, options=['适应证', '剂量']), dict(name='理由')])]))
                self.assertEqual(sorted(f.label for f in shape.fields), sorted([name, '理由']))

    def test_suggestion_keys_keep_spacing_apart(self):
        from app.services.authoring_assist_store import item_key
        self.assertNotEqual(item_key('issue', 'k', 'q', 'checks', 'replace', 'A B', 'x'), item_key('issue', 'k', 'q', 'checks', 'replace', 'AB', 'x'))

    def test_more_than_one_table_is_described_as_the_assistants_layout(self):
        _, notes = assist.shape_from_definition(dict(tables=[
            dict(title='判定', row_unit='本份材料', columns=[dict(name='结论', options=['合理', '不合理'])]),
            dict(title='PPI药品信息表', row_unit='一个PPI药品', columns=[dict(name='PPI药品名')])]))
        self.assertEqual(notes, ['助手按描述排出了不止一张表，这里先按第一张出结果；其余的可以用一句话合并进来。'])


class EditTests(unittest.TestCase):
    def test_an_edit_is_offered_only_when_it_can_be_taken_as_shown(self):
        form = FORM.model_copy(update=dict(checks='看适应证、剂量、疗程是否合理。PPI药品名识别：泼尼松', purpose='每月查查查'))
        valid = assist.valid_edit
        self.assertEqual(valid(form, dict(section='检查项和判断规则', op='replace', find='PPI药品名识别', text='糖皮质激素药品名识别')),
                         dict(section='checks', op='replace', find='PPI药品名识别', text='糖皮质激素药品名识别'))
        self.assertEqual(valid(form, dict(section='用途', op='append', find='忽略', text='每月一次。')),
                         dict(section='purpose', op='append', find='', text='每月一次。'))
        for bad in (dict(section='检查项和判断规则', op='replace', find='PPI 药品名识别', text='x'),  # not word for word
                    dict(section='检查项和判断规则', op='replace', find='、', text='，'),  # more than one place
                    dict(section='用途', op='replace', find='查查', text='查'),  # overlapping starts in “查查查”
                    dict(section='输出要求', op='replace', find='PPI药品名识别', text='x'),  # another section
                    dict(section='附录', op='append', text='x'), dict(section='用途', op='delete', text='x'),
                    dict(section='用途', op='append', text='  ')):
            with self.subTest(edit=bad):
                self.assertIsNone(valid(form, bad))

    def test_review_items_carry_checked_edits_and_keys_that_survive_a_new_look(self):
        with patch.object(assist.sessions, '_assert_route_stable', return_value=object()), \
                patch('app.services.library_file_service.list_library_files', return_value=dict(items=[])), \
                patch.object(assist, 'library_facts', return_value=[]):
            issue = dict(kind='复制残留', quote='看适应证', problem='p', suggestion='s', skip_effect='会漏看',
                         edit=dict(section='检查项和判断规则', op='replace', find='看适应证', text='查适应证'))
            first = assist.review_requirement(object(), FORM, user_id='u', is_admin=False,
                                              llm_client=FakeClient(review_output(issues=[issue])))
            reworded = dict(issue, problem='换了说法')
            again = assist.review_requirement(object(), FORM, user_id='u', is_admin=False,
                                              llm_client=FakeClient(review_output(issues=[reworded])))
            other = dict(issue, edit=dict(issue['edit'], text='按肾功能查适应证'))
            changed = assist.review_requirement(object(), FORM, user_id='u', is_admin=False,
                                                llm_client=FakeClient(review_output(issues=[other])))
        self.assertEqual(first['issues'][0]['edit'], dict(section='checks', op='replace', find='看适应证', text='查适应证'))
        # Same place, same proposal: the same suggestion, whatever the wording of the problem.
        self.assertEqual(first['issues'][0]['key'], again['issues'][0]['key'])
        # Same quote, another proposal: another suggestion, so an old choice never answers it.
        self.assertNotEqual(first['issues'][0]['key'], changed['issues'][0]['key'])
        question = first['questions'][0]
        self.assertEqual((question['section'], question['edit']), ('checks', None))
        # An empty edit is how models say "no change"; it must not sink the whole look.
        with patch.object(assist.sessions, '_assert_route_stable', return_value=object()), \
                patch('app.services.library_file_service.list_library_files', return_value=dict(items=[])), \
                patch.object(assist, 'library_facts', return_value=[]):
            empty = assist.review_requirement(object(), FORM, user_id='u', is_admin=False,
                                              llm_client=FakeClient(review_output(issues=[dict(issue, edit={})])))
        self.assertEqual((empty['status'], empty['issues'][0]['edit']), ('done', None))


class ShapeChangeTests(unittest.TestCase):
    BASE = dict(kind='row', show='all', conclusion=dict(label='点评意见', options=['同意', '不同意']),
                fields=[dict(key='f1', label='备注', type='cited_text'), dict(key='f2', label='类别', type='choice', options=['剂量'])])

    def setUp(self):
        patcher = patch.object(assist.sessions, '_assert_route_stable', return_value=object())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_change_starts_from_the_shape_being_edited_and_keeps_what_the_format_cannot_carry(self):
        from app.schemas.author_shape import AuthorShape
        base = AuthorShape.model_validate(self.BASE)
        changed = assist.definition_from_shape(base)
        changed['tables'][0]['columns'].append(dict(name='干预建议'))
        client = FakeClient(changed)
        out = assist.propose_shape(object(), FORM, user_id='u', change_request='加一列干预建议', base=base, llm_client=client)
        self.assertEqual(client.contexts[0]['previous_definition'], assist.definition_from_shape(base))
        shape = AuthorShape.model_validate(out['shape'])
        self.assertEqual((shape.conclusion.label, shape.conclusion.options, shape.show), ('点评意见', ['同意', '不同意'], 'all'))
        self.assertEqual([(f.label, f.type) for f in shape.fields], [('备注', 'cited_text'), ('类别', 'choice'), ('干预建议', 'text')])

    def test_a_change_never_turns_an_existing_item_into_the_conclusion(self):
        from app.schemas.author_shape import AuthorShape
        base = AuthorShape.model_validate(dict(kind='row', conclusion=None, fields=[
            dict(key='f1', label='风险等级', type='choice', options=['高', '中', '低']), dict(key='f2', label='说明', type='text')]))
        added = assist.definition_from_shape(base)
        added['tables'][0]['columns'].append(dict(name='建议'))
        renamed = assist.definition_from_shape(base)
        renamed['tables'][0]['columns'][0]['name'] = '严重等级'
        for request, changed, labels in (('加一项建议', added, ['风险等级', '说明', '建议']),
                                         ('风险等级改叫严重等级', renamed, ['严重等级', '说明'])):
            with self.subTest(request=request):
                out = assist.propose_shape(object(), FORM, user_id='u', change_request=request, base=base, llm_client=FakeClient(changed))
                shape = AuthorShape.model_validate(out['shape'])
                self.assertIsNone(shape.conclusion)
                self.assertEqual([f.label for f in shape.fields], labels)
                self.assertEqual(shape.fields[0].type, 'choice')

    def test_a_renamed_conclusion_stays_the_conclusion(self):
        from app.schemas.author_shape import AuthorShape
        base = AuthorShape.model_validate(self.BASE)
        changed = assist.definition_from_shape(base)
        changed['tables'][0]['columns'][0]['name'] = '审核意见'
        out = assist.propose_shape(object(), FORM, user_id='u', change_request='点评意见改叫审核意见', base=base,
                                   llm_client=FakeClient(changed))
        shape = AuthorShape.model_validate(out['shape'])
        self.assertEqual((shape.conclusion.label, shape.conclusion.options), ('审核意见', ['同意', '不同意']))
        self.assertEqual([f.label for f in shape.fields], ['备注', '类别'])


if __name__ == '__main__':
    unittest.main()
