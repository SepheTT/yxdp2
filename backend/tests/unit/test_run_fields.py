"""Run-time questions: one task-independent owner for schema, model text and readback."""
from tests.support import test_env  # noqa: F401

import unittest

from app.schemas.authoring_form import AuthoringFormInput, RunField
from app.services import run_fields as asked
from app.services.skill_run_service import _build_input_text

RECORD_SCHEMA = {'fields': [dict(key='encounter', label='病历', type='encounter', required=True),
                            dict(key='focus_scope', label='关注范围', type='textarea', required=False)]}
DECLARED = [dict(key='ask_0a1b2c3d', label='患者体重（kg）', example='62', required=True, yes_no=False),
            dict(key='ask_9f8e7d6c', label='出院后是否继续用抗凝药', example='', required=False, yes_no=True)]


def version_with(fields):
    return dict(logic_notes='# 写报告', input_schema=asked.merge_into_schema(RECORD_SCHEMA, fields))


def trial_entry(version, text_inputs):
    """skill_run_service.stream_skill_run (studio trial) for an encounter run."""
    text_inputs, block, _ = asked.split_inputs(version, text_inputs)
    input_text = _build_input_text(version, text_inputs)
    if not input_text.strip():
        input_text = "分析本次绑定的一次就诊。"
    return asked.with_block(input_text, block)


def formal_entry(version, normalized):
    """general_task_service.create_general_task (formal run) for an encounter run."""
    normalized, block, _ = asked.split_inputs(version, normalized)
    return asked.with_block(_build_input_text(version, normalized) or "分析本次绑定的一次就诊。", block)


class RunFieldsTest(unittest.TestCase):
    def test_schema_fields_follow_the_declaration(self):
        schema = asked.merge_into_schema(RECORD_SCHEMA, DECLARED)
        self.assertEqual(schema['fields'][:2], RECORD_SCHEMA['fields'])
        self.assertEqual(schema['fields'][2:], [
            dict(key='ask_0a1b2c3d', label='患者体重（kg）', required=True, asked_at_run=True, type='text',
                 maxLength=200, example='62'),
            dict(key='ask_9f8e7d6c', label='出院后是否继续用抗凝药', required=False, asked_at_run=True, type='select',
                 options=[dict(value='是', label='是'), dict(value='否', label='否')])])
        # Re-merging replaces, never duplicates.
        self.assertEqual(asked.merge_into_schema(schema, DECLARED), schema)

    def test_generated_keys_never_take_a_platform_or_existing_key(self):
        self.assertTrue({'encounter', 'focus_scope', 'input', 'notes', 'file', 'mapping', 'material'} <= asked.RESERVED_KEYS)
        # A rule-package or other field already holding the key is refused, not overwritten.
        with self.assertRaises(ValueError):
            asked.merge_into_schema({'fields': [dict(key='ask_0a1b2c3d', label='规则包字段', type='text',
                                                     decision_input='q1')]}, DECLARED)
        rows = asked.assign_keys([dict(label='甲'), dict(DECLARED[0])], DECLARED)
        self.assertEqual(rows[1]['key'], 'ask_0a1b2c3d')
        self.assertRegex(rows[0]['key'], r'^ask_[0-9a-f]{8}$')
        self.assertNotIn(rows[0]['key'], {'ask_0a1b2c3d', 'ask_9f8e7d6c'})
        with self.assertRaises(ValueError):
            asked.assign_keys([dict(label='甲', key='ask_ffffffff')], DECLARED)

    def test_model_block_binds_answers_verbatim_and_names_the_missing(self):
        version = version_with(DECLARED)
        rest, block, items = asked.split_inputs(version, {'focus_scope': '出院用药', 'ask_0a1b2c3d': ' 23 '})
        self.assertEqual(rest, {'focus_scope': '出院用药'})
        self.assertEqual(block, '【使用者本次填写】\n患者体重（kg）：23\n出院后是否继续用抗凝药：使用者未填写')
        self.assertEqual([item['value'] for item in items], ['23', None])

    def test_trial_and_formal_entries_give_the_model_the_same_text(self):
        version = version_with(DECLARED)
        for inputs in ({'ask_0a1b2c3d': '23', 'ask_9f8e7d6c': '是'}, {'ask_0a1b2c3d': '23', 'focus_scope': '出院带药'},
                       {'ask_0a1b2c3d': '', 'ask_9f8e7d6c': ''}, {}):
            self.assertEqual(trial_entry(version, dict(inputs)), formal_entry(version, dict(inputs)))
        self.assertEqual(trial_entry(version, {'ask_0a1b2c3d': '23'}),
                         '分析本次绑定的一次就诊。\n\n【使用者本次填写】\n患者体重（kg）：23\n出院后是否继续用抗凝药：使用者未填写')

    def test_versions_without_questions_are_untouched(self):
        version = dict(logic_notes='# 写报告', input_schema=RECORD_SCHEMA)
        inputs = {'focus_scope': '出院用药'}
        rest, block, items = asked.split_inputs(version, inputs)
        self.assertIs(rest, inputs)
        self.assertEqual((block, items), ('', []))
        self.assertEqual(asked.with_block('原文', block), '原文')
        self.assertEqual(asked.snapshot_fields(version), [])
        self.assertIsNone(asked.run_answers({}, {'general_input': inputs}))
        # A hand-written marker on a platform key is not a declared question.
        forged = dict(input_schema={'fields': [dict(key='focus_scope', label='关注范围', type='text', asked_at_run=True)]})
        self.assertEqual(asked.asked_fields(forged), [])

    def test_readback_projects_the_frozen_questions(self):
        version = version_with(DECLARED)
        snapshot = {asked.MARKER: asked.snapshot_fields(version)}
        self.assertEqual(asked.run_answers(snapshot, {'general_input': {'ask_9f8e7d6c': '否'}}),
                         [dict(key='ask_0a1b2c3d', label='患者体重（kg）', value=None),
                          dict(key='ask_9f8e7d6c', label='出院后是否继续用抗凝药', value='否')])

    def test_missing_names_and_values(self):
        version = version_with(DECLARED)
        self.assertEqual(asked.missing_labels(version, ['ask_0a1b2c3d', 'encounter']), ['患者体重（kg）', 'encounter'])
        self.assertEqual(asked.missing_required(DECLARED, {'ask_0a1b2c3d': '  '}), ['患者体重（kg）'])
        self.assertEqual(asked.clean_values(DECLARED, {'ask_0a1b2c3d': '23', 'other': 'x'}), {'ask_0a1b2c3d': '23'})
        for bad in ({'ask_9f8e7d6c': '可能'}, {'ask_0a1b2c3d': 'x' * 201}, {'ask_0a1b2c3d': 3}):
            with self.assertRaises(ValueError):
                asked.clean_values(DECLARED, bad)

    def test_form_without_questions_serialises_as_before(self):
        form = AuthoringFormInput(name='报告')
        self.assertNotIn('run_fields', form.model_dump())
        with_questions = AuthoringFormInput(name='报告', run_fields=[RunField(**DECLARED[0])])
        self.assertEqual(with_questions.model_dump()['run_fields'][0]['label'], '患者体重（kg）')
        with self.assertRaises(ValueError):
            AuthoringFormInput(name='报告', run_fields=[RunField(label='体重')])
        with self.assertRaises(ValueError):
            AuthoringFormInput(name='报告', run_fields=[RunField(**DECLARED[0]), RunField(**dict(DECLARED[1], label='患者体重（kg）'))])
        with self.assertRaises(ValueError):
            RunField(label='一' * 31)
        self.assertEqual(RunField(label=' 体重 ', yes_no=True, example='62').model_dump(),
                         dict(key=None, label='体重', example='', required=True, yes_no=True))


LIST = dict(key='ask_00aa11bb', label='本月重点药品名单', example='', required=True, yes_no=False,
            name_list=True, list_section='重点药品评价')


class NameListFieldTest(unittest.TestCase):
    def test_schema_and_shape_of_a_name_list(self):
        version = version_with([*DECLARED, LIST])
        field = asked.asked_fields(version)[-1]
        self.assertEqual(field, dict(key='ask_00aa11bb', label='本月重点药品名单', required=True, asked_at_run=True,
                                     type='textarea', maxLength=asked.LIST_MAX, name_list=True, list_section='重点药品评价'))
        self.assertEqual(asked.name_list_field(version), field)
        self.assertIsNone(asked.name_list_field(version_with(DECLARED)))
        for bad in (dict(field, list_section=''), dict(field, name_list=None), dict(field, type='text')):
            self.assertFalse(asked.is_asked_field(bad))
        from app.schemas.general_authoring import AuthoringField
        AuthoringField.model_validate(field)
        with self.assertRaises(ValueError):
            AuthoringField.model_validate(dict(field, name_list=None, list_section=None))  # 5000 only for a list
        with self.assertRaises(ValueError):
            AuthoringField.model_validate(dict(key='note', label='备注', type='textarea', maxLength=501))

    def test_old_questions_keep_their_saved_shape(self):
        old = RunField(**DECLARED[0]).model_dump()
        self.assertEqual(old, DECLARED[0])
        self.assertEqual(RunField(**LIST).model_dump(), LIST)
        for bad in (dict(LIST, yes_no=True), dict(LIST, list_section=''), dict(DECLARED[0], list_section='重点药品评价')):
            with self.assertRaises(ValueError):
                RunField(**bad)
        with self.assertRaises(ValueError):
            AuthoringFormInput(name='报告', run_fields=[RunField(**LIST), RunField(**dict(LIST, key='ask_11bb22cc', label='另一份'))])

    def test_compile_requires_a_report_section(self):
        from app.schemas.author_shape import AuthorShape
        form = AuthoringFormInput(name='报告', run_fields=[RunField(**LIST)],
                                  author_shape=AuthorShape(kind='sections', sections=[dict(key='a', title='重点药品评价', cited=True)]))
        spec = dict(input_schema=RECORD_SCHEMA)
        asked.compile_form(form, spec)
        self.assertTrue(spec['input_schema']['fields'][-1]['name_list'])
        other = form.model_copy(update=dict(author_shape=AuthorShape(kind='sections', sections=[
            dict(key='a', title='结论', cited=True)])))
        with self.assertRaisesRegex(ValueError, 'run_field_list_section_unknown'):
            asked.compile_form(other, dict(input_schema=RECORD_SCHEMA))

    def test_long_list_is_kept_whole_and_over_cap_refused_with_reason(self):
        version = version_with([*DECLARED, LIST])
        pasted = '\n'.join(['0.9%氯化钠注射液(100ml:0.9g/山东科伦)'] * 120)
        self.assertGreater(len(pasted), asked.VALUE_MAX)
        self.assertEqual(asked.clean_values([LIST], {LIST['key']: pasted}), {LIST['key']: pasted})
        asked.require_fitting(version, {LIST['key']: pasted, 'ask_0a1b2c3d': '62'})
        _, block, items = asked.split_inputs(version, {LIST['key']: pasted})
        self.assertEqual(items[-1]['value'], pasted.strip())
        self.assertIn(pasted.strip(), block)
        for inputs, message in (({LIST['key']: 'x' * 5001}, '本月重点药品名单超过 5000 字（现在 5001 字）'),
                                ({'ask_0a1b2c3d': 'x' * 201}, '患者体重（kg）超过 200 字'),
                                ({LIST['key']: ['甲', '乙']}, '本月重点药品名单只能填文字')):
            with self.subTest(message=message):
                with self.assertRaises(asked.RunFieldTooLong) as caught:
                    asked.require_fitting(version, inputs)
                self.assertIn(message, caught.exception.detail['message'])
        with self.assertRaises(ValueError):
            asked.clean_values([LIST], {LIST['key']: 'x' * 5001})

    def test_both_entries_refuse_an_over_long_answer(self):
        from app.services.skill_run_router_service import map_general_task_error
        error = asked.RunFieldTooLong(asked.oversized(version_with([LIST]), {LIST['key']: 'x' * 5001}))
        mapped = map_general_task_error(error)
        self.assertEqual((mapped.status_code, mapped.detail['code']), (422, 'run_field_too_long'))


if __name__ == '__main__':
    unittest.main()
