from tests.support import test_env  # noqa: F401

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
    return dict(job=dict(what='抽查激素', object='单个病人病历'), split=dict(needed=False, parts=[]), written=WRITTEN,
                issues=[dict(kind='前后矛盾', quote='看适应证', quote2='给每份病历一个结论', problem='p', suggestion='建议…，请确认'),
                        dict(kind='复制残留', quote='原文里没有这句', problem='p', suggestion='s'),
                        dict(kind='前后矛盾', quote='看适应证', problem='只有一处', suggestion='s')],
                questions=[dict(gap='结论选项', question='结论有哪几种？', why='不定会乱', suggestion='结论分合理、不合理'),
                           dict(gap='结果样子', question='结果要哪些列？', why='已写还问'),
                           dict(gap='判断标准', question='剂量按什么判？', why='w')],
                documents=['《糖皮质激素类药物临床应用指导原则（2023年版）》', '本院激素管理规定', '药品说明书库', '药物相互作用库'], **extra)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(assist.sessions, '_assert_route_stable', return_value=object())
        patcher.start()
        self.addCleanup(patcher.stop)
        library = patch('app.services.library_file_service.list_library_files', side_effect=self.library)
        library.start()
        self.addCleanup(library.stop)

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

    def test_named_documents_match_only_the_same_edition(self):
        out = assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=FakeClient(review_output()))
        docs = {d['name']: d for d in out['documents']}
        guide = docs['糖皮质激素类药物临床应用指导原则（2023年版）']
        self.assertEqual((guide['status'], [c['file_id'] for c in guide['candidates']]), ('matched', ['f1']))
        self.assertEqual(docs['本院激素管理规定']['status'], 'missing')
        self.assertEqual(set(docs), {'糖皮质激素类药物临床应用指导原则（2023年版）', '本院激素管理规定'})

    def test_format_failure_retries_once_then_reports_without_blocking(self):
        client = FakeClient(ValueError('bad json'), ValueError('still bad'))
        out = assist.review_requirement(object(), FORM, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual(out['status'], 'failed')
        self.assertIn('bad json', client.contexts[1]['previous_format_error'])


class ShapeTests(unittest.TestCase):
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
        self.assertEqual(shape.conclusion.label, '申诉结论')
        self.assertEqual([s.title for s in shape.sections], ['申诉理由', '附件说明'])

    def test_batch_with_sections_folds_them_into_columns_and_says_so(self):
        shape, notes = assist.shape_from_definition(dict(
            tables=[dict(title='表', row_unit='一份病历', columns=[dict(name='结论', options=['合理', '不合理'])])],
            sections=[dict(title='分析')]))
        self.assertEqual((shape.kind, [f.label for f in shape.fields]), ('row', ['分析']))
        self.assertTrue(notes)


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
