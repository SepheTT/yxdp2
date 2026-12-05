from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import authoring_workspace_core as core
from app.services.authoring_form_service import AuthoringFormError


def replay_target(test, *, run_id, skill_id, original_version, next_version_id, material, parts, author_text,
                  before, after):
    original_material = deepcopy(material)
    units = core.result_units(run_id, parts)
    test.assertEqual(len({unit['unit_id'] for unit in units}), len(units))
    marks = [dict(mark_id=str(index), run_id=run_id, unit_id=unit['unit_id'],
                  unit_digest=unit['unit_digest'], text='核对这处') for index, unit in enumerate(units[:2])]
    test.assertEqual(len(core.checked_marks(run_id, units, marks, [marks[0]])), 2)
    for forged in [dict(marks[0], run_id='another'), dict(marks[0], unit_digest='old')]:
        with test.assertRaisesRegex(AuthoringFormError, 'workspace_result_changed'):
            core.checked_marks(run_id, units, marks, [forged])
    suggestions = [dict(mark_id=marks[0]['mark_id'], before=before, after=after)]
    changes = core.merge_changes(author_text, marks, suggestions)
    changes[0]['choice'], changes[1]['choice'] = 'apply', 'skip'
    revised = core.confirmed_text(author_text, changes)
    test.assertEqual(revised, author_text.replace(before, after, 1))
    test.assertNotEqual(revised, author_text)
    v2 = dict(original_version, skill_version_id=next_version_id, logic_notes=revised)
    adapter = SimpleNamespace(build_preview_request=lambda version, frozen: {'inputs': frozen})
    skill, target, request = core.preview_call(skill_id=skill_id, version_id=next_version_id, version=v2, material=material,
                                                adapter=adapter, author_text=revised)
    test.assertEqual((skill, target), (skill_id, next_version_id))
    test.assertEqual(request.inputs, original_material)
    test.assertEqual(material, original_material)
    with test.assertRaisesRegex(AuthoringFormError, 'workspace_version_source_changed'):
        core.preview_call(skill_id=skill_id, version_id=next_version_id, version=original_version, material=material,
                          adapter=adapter, author_text=revised)
    return len(units), sum(bool(unit['source_ids']) for unit in units)


class WorkspaceCoreTests(unittest.TestCase):
    def test_self_edit_operations_for_all_workspace_adapters(self):
        from app.services import authoring_workspace_checking as checking, authoring_workspace_document as document
        from app.services import authoring_workspace_table as table, authoring_workspace_workflow as workflow
        from app.services import authoring_workspace_writing as writing, workspace_material_binding as binding
        from app.services import workspace_workflow_chain as chain
        from app.services.workspace_workflow_result import chain_unit_id

        original = '😀保留原文。\n示例：这段只是例子。'
        other = '其他步骤。'
        requirements = dict(version=2, steps=[
            dict(text=other, source='private', role=chain.READER, input_key=chain.FILE_FIELD, columns=[]),
            dict(text=original, source='private', role=chain.WRITER, input_key=chain.HANDOFF_FIELD)])
        step = chain.steps(requirements)[1]['node']
        adapters = [
            (document, {}, {}, original, 'row:1', 'document'),
            (checking, {}, {}, original, 'record:c', 'c'),
            (table, {}, {'checks': [{'check_id': 'c', 'label': '核对', 'source_quote': original}]},
             original, 'row:c', 'c'),
            (writing, {}, {'sections': [{'key': 's', 'title': '小结', 'source_quotes': [original]}]},
             original, 's:0', 's'),
            (workflow, {binding.KEY: {'kind': 'step_chain'}}, requirements, other + original, chain_unit_id(step), step),
        ]
        operations = [
            ('replace', None, '逐字保留。\n示例：这段只是例子。'),
            ('append', 'inline', '😀保留原文。逐字保留。\n示例：这段只是例子。'),
            ('append', 'line', '😀保留原文。\n逐字保留。\n示例：这段只是例子。'),
            ('insert', None, '😀保留原文。\n逐字保留。\n示例：这段只是例子。'),
        ]
        check = {'check_id': 'c', 'label': '核对', 'instruction': '核对\n' + original}
        with patch('app.services.check_items_contract.declaration', return_value={'checks': [check]}):
            for adapter, version, shape, text, unit, key in adapters:
                for operation, placement, expected in operations:
                    with self.subTest(adapter=adapter.KEY, operation=operation, placement=placement):
                        mark = dict(run_id='run', unit_id=None if operation == 'insert' else unit, unit_digest='result')
                        scope = adapter.self_edit_scopes(version, shape, text, mark['unit_id'])
                        anchor = next(iter(core.self_edit_anchors(text, key, scope[key])))
                        choice = dict(operation=operation, placement=placement, target=key, self_text='逐字保留。',
                                      anchor_id=None if operation == 'insert' else anchor)
                        edit = core.plan_self_edit(text, scope, choice, mark, 'base')
                        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
                        revised = core.confirmed_text(text, changes)
                        self.assertEqual(revised, (other if adapter is workflow else '') + expected)
                        if adapter is workflow:
                            amended = workflow._amended_steps(chain.steps(requirements), {'changes': changes})
                            self.assertEqual([item['text'] for item in amended], [other, expected])
                        plan = core.self_edit_readback_plan(text, changes, core.confirmed_edits(text, changes),
                            step_cuts=workflow.revision_step_cuts(shape) if adapter is workflow else None)
                        place, = core.edit_readback(revised, {key: ('目标要求', expected)}, plan)
                        self.assertTrue(place['landed'])
                        self.assertEqual(place['body']['quote'], '逐字保留。')
                        absent, = core.edit_readback(revised, {key: ('目标要求', '另一句。')}, plan)
                        self.assertFalse(absent['landed'])
                        self.assertIsNone(absent['instruction'])
        self.assertEqual(workflow.self_edit_scopes({}, {}, original, None), {})

    def test_self_edit_rejects_ambiguous_duplicate_wrong_target_and_stale_anchor_or_result(self):
        text = '重复。重复。唯一。另一句。'
        scopes = {'step_2': core.edit_scope('第2步', [(0, len(text) - len('另一句。'))], step=2)}
        (anchor,) = core.self_edit_anchors(text, 'step_2', scopes['step_2'])
        units = core.result_units('run', [('step_2', '原结论', [])])
        mark = dict(mark_id='m', run_id='run', unit_id='step_2', unit_digest=units[0]['unit_digest'], text='调整')
        choice = dict(operation='replace', target='step_2', anchor_id=anchor, self_text='新句。')
        for broken, code in [
            (dict(choice, before='重复。'), 'workspace_edit_anchor_changed'),
            (dict(choice, self_text='另一句。'), 'workspace_edit_already_exists'),
            (dict(choice, target='step_3'), 'workspace_edit_target_mismatch'),
            (dict(choice, step=3), 'workspace_edit_target_mismatch'),
            (dict(choice, anchor_id='old'), 'workspace_edit_anchor_changed'),
        ]:
            with self.subTest(code=code, broken=broken), self.assertRaisesRegex(AuthoringFormError, code):
                core.plan_self_edit(text, scopes, broken, mark, 'base')
        self.assertEqual(list(core.self_edit_anchors(text, 'step_2', scopes['step_2']).values())[0][0], '唯一。')
        changed = core.result_units('run', [('step_2', '当前结论', [])])
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_result_changed'):
            core.checked_marks('run', changed, [], [mark])

    def test_scoped_readback_uses_each_adapter_execution_field(self):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_workspace_checking as checking, authoring_workspace_document as document
        from app.services import authoring_workspace_table as table, authoring_workspace_workflow as workflow
        from app.services import authoring_workspace_writing as writing, check_items_contract as contract
        from app.services import workspace_material_binding as binding, workspace_workflow_chain as chain
        from app.services.workspace_workflow_result import chain_unit_id

        text = '保留原文。'
        edited = '逐句保留原文。'
        check = dict(check_id='c', label='核对范围', instruction=edited,
                     assessed_basis_roles=list(contract.ROLES), scope_basis_roles=['object_original'])
        check_version = dict(logic_notes=edited, skill_config_json={'record_reading_contract': contract.MARKER},
            output_schema_json={'result_contract': dict(schema_version=contract.SCHEMA, kind='patient_record_report',
                object_collection='medication_entries', checks=[check])})
        table_version = dict(logic_notes=edited, skill_config_json={'table_review_contract': contract.TABLE_MARKER},
            output_schema_json={'result_contract': dict(schema_version=contract.SCHEMA, kind='table_review_report',
                object_collection='table_objects', checks=[dict(check, no_concern_basis_roles=['object_original'])])})
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=text))
        _, shape = writing.prepare_form(form, dict(sections=[dict(key='s', title='第一节', source_quotes=[text])]))
        mark = dict(run_id='run', unit_id=None, unit_digest='digest')
        scopes = writing.self_edit_scopes({}, shape, text, None)
        edit = core.plan_self_edit(text, scopes, dict(operation='insert', target='s', self_text=edited), mark, 'v1')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(text, changes)
        amended = core.apply_edits(text, edits)
        revised, _ = writing.revise_form(form, shape, amended, edits, [], feedback={'changes': changes})
        writer_version = dict(logic_notes=amended,
            skill_config_json={'writing_section_requirements': revised.writing_section_requirements},
            output_schema_json={'author_shape': revised.author_shape.model_dump()})
        requirements = dict(version=2, steps=[
            dict(text=text, source='private', role=chain.READER, input_key=chain.FILE_FIELD, columns=[]),
            dict(text=text, source='private', role=chain.WRITER, input_key=chain.HANDOFF_FIELD)])
        first, second = [item['node'] for item in chain.steps(requirements)]
        declaration = {binding.KEY: {'kind': 'step_chain', 'requirements': requirements}}
        scopes = workflow.self_edit_scopes(declaration, requirements, text + text, chain_unit_id(second))
        self.assertEqual(set(scopes), {second})
        first_scope = workflow.self_edit_scopes(declaration, requirements, text + text, chain_unit_id(first))
        foreign = next(iter(core.self_edit_anchors(text + text, first, first_scope[first])))
        choice = dict(operation='replace', target=first, self_text=edited, anchor_id=foreign)
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_target_mismatch'):
            core.plan_self_edit(text + text, scopes, choice, dict(mark, unit_id=chain_unit_id(second)), 'v1')
        graph = chain.definition([dict(skill_id='reader', version_id='r1'), dict(skill_id='writer', version_id='w2')],
                                 requirements)
        chain_version = dict(declaration, logic_notes=text + '\n' + edited, compiled_dsl_json=graph)
        writer_draft, _ = workflow._writer_draft('source', '工作流', {'text': edited})
        writer_prompt = writer_draft['skill_spec']['system_prompt']

        for adapter, version, key in [
            (checking, check_version, 'c'), (table, table_version, 'c'), (writing, writer_version, 's'),
            (document, {'logic_notes': edited}, 'document'), (workflow, chain_version, second),
        ]:
            with self.subTest(adapter=adapter.KEY), patch.object(workflow, 'fetch_one',
                    side_effect=lambda _conn, _sql, target: {
                        'logic_notes': writer_prompt if target == ('writer', 'w2') else text}):
                instructions = adapter.self_edit_instructions(None, version, {key})
                plan = [('m', dict(target=key, self_text=edited, after=edited, quote_offset=0,
                    patch_start_utf16=core.utf16_length(text + '\n') if adapter is workflow else 0,
                    instruction_fragment=edited, instruction_quote_offset=0, in_example=False))]
                if adapter is writing:
                    plan = core.self_edit_readback_plan(text, changes, edits)
                place, = core.edit_readback(version['logic_notes'], instructions, plan)
                self.assertTrue(place['landed'], place)

    def test_readback_requires_the_expected_body_span_and_the_requirement_not_its_example(self):
        text = '😀说明。\n## 输出示例\n合成内容。'
        scopes = {'c': core.edit_scope('核对', [(0, len(text))])}
        mark = dict(run_id='run', unit_id=None, unit_digest='result')
        edit = core.plan_self_edit(text, scopes, dict(operation='insert', target='c', self_text='保留出处。'),
                                   mark, 'base')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(text, changes)
        plan = core.self_edit_readback_plan(text, changes, edits)
        body = core.apply_edits(text, edits)
        for instruction in ('不保留出处。', '## 输出示例\n保留出处。'):
            with self.subTest(instruction=instruction):
                place, = core.edit_readback(body, {'c': ('核对', instruction)}, plan)
                self.assertEqual(place['body']['start_utf16'], core.utf16_length('😀说明。\n'))
                self.assertIsNone(place['instruction'])
                self.assertFalse(place['landed'])
        wrong_body = text.replace('合成内容。', '保留出处。')
        place, = core.edit_readback(wrong_body, {'c': ('核对', body)}, plan)
        self.assertIsNone(place['body'])
        self.assertFalse(place['landed'])
        place, = core.edit_readback(body, {'c': ('核对', body)}, plan)
        self.assertIn('## 输出示例', place['instruction']['context_after'])
        self.assertTrue(place['landed'])

    def test_replace_can_shorten_the_removed_quote_but_rejects_duplicates_elsewhere(self):
        mark = dict(run_id='run', unit_id='row', unit_digest='result')
        choice = dict(operation='replace', target='c', self_text='保留原文。')
        original = '必须保留原文。'
        for text in (original, original + '\n只在这处保留原文。'):
            scopes = {'c': core.edit_scope('核对', [(0, len(original))])}
            anchor, = core.self_edit_anchors(text, 'c', scopes['c'])
            choice['anchor_id'] = anchor
            if text == original:
                edit = core.plan_self_edit(text, scopes, choice, mark, 'base')
                self.assertEqual(core.confirmed_text(text, [dict(mark_id='m', choice='self', self_edit=edit)]),
                                 choice['self_text'])
            else:
                with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_already_exists'):
                    core.plan_self_edit(text, scopes, choice, mark, 'base')

    def test_insert_stays_before_the_heading_on_original_line_boundaries(self):
        mark = dict(run_id='run', unit_id=None, unit_digest='result')
        choice = dict(operation='insert', target='c', self_text='新增要求。')
        for newline, heading in (('\r\n', '## 示例'), ('\n', '## 输出示例'), ('\r\n', '## 输出示例')):
            text = newline.join(('原要求。', heading, '示例内容。'))
            edit = core.plan_self_edit(text, {'c': core.edit_scope('核对', [(0, len(text))])}, choice, mark, 'base')
            self.assertEqual(core.confirmed_text(text, [dict(mark_id='m', choice='self', self_edit=edit)]),
                             newline.join(('原要求。', '新增要求。', heading, '示例内容。')))
        text = '开头有 ## 输出示例\n仍是要求。'
        left = text.index('##')
        edit = core.plan_self_edit(text, {'c': core.edit_scope('核对', [(left, len(text))])}, choice, mark, 'base')
        self.assertEqual(edit['span'][0], core.utf16_length(text))

    def test_append_line_completes_both_line_boundaries_and_inline_is_unaffected(self):
        text = '原句。下一句。\r\n末句。'
        scopes = {'c': core.edit_scope('核对', [(0, len(text))])}
        mark = dict(run_id='run', unit_id='row', unit_digest='result')
        anchor = next(iter(core.self_edit_anchors(text, 'c', scopes['c'])))
        for placement, expected in [('line', '原句。\r\n补句。\r\n下一句。\r\n末句。'),
                                    ('inline', '原句。补句。下一句。\r\n末句。')]:
            edit = core.plan_self_edit(text, scopes, dict(operation='append', placement=placement, target='c',
                anchor_id=anchor, self_text='补句。'), mark, 'base')
            self.assertEqual(core.confirmed_text(text, [dict(mark_id='m', choice='self', self_edit=edit)]), expected)

    def test_adjacent_workflow_steps_can_insert_at_the_same_global_offset(self):
        from app.services import authoring_workspace_workflow as workflow

        first, second = '原要求。', '## 输出示例\n示例内容。'
        text = first + second
        scopes = {'one': core.edit_scope('第一步', [(0, len(first))], step=1),
                  'two': core.edit_scope('第二步', [(len(first), len(text))], step=2)}
        mark = dict(run_id='run', unit_id=None, unit_digest='result')

        def choice(mark_id, target, new):
            return dict(mark_id=mark_id, choice='self', self_edit=core.plan_self_edit(
                text, scopes, dict(operation='insert', target=target, self_text=new), mark, 'base'))

        changes = [choice('a', 'two', '第二条。'), choice('z', 'one', '第一条。')]
        amended = workflow._amended_steps([dict(text=first), dict(text=second)],
            {'changes': changes}, step_cuts=[len(first)])
        expected = [first + '\n第一条。', '第二条。\n' + second]
        self.assertEqual([step['text'] for step in amended], expected)
        edits = core.confirmed_edits(text, changes, step_cuts=[len(first)])
        plan = core.self_edit_readback_plan(text, changes, edits, step_cuts=[len(first)])
        self.assertTrue(all(place['landed'] for place in core.edit_readback(
            ''.join(expected), {'one': ('第一步', expected[0]), 'two': ('第二步', expected[1])}, plan)))
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edits_overlap'):
            core.confirmed_edits(text, [changes[1], choice('y', 'one', '额外要求。')], step_cuts=[len(first)])

    def test_legacy_unique_partial_quote_rebinds_and_ambiguous_quote_requires_reselection(self):
        from app.services import authoring_workspace_service as workspace

        text = '逐字保留出处。'
        scopes = {'c': core.edit_scope('核对', [(0, len(text))])}
        mark = dict(mark_id='m', run_id='run', unit_id='row', unit_digest='result')
        legacy = dict(mark_id='m', choice='self', self_before='出处', self_text='资料名称')
        resolve = lambda choice, mark: core.plan_self_edit(text, scopes, choice, mark, 'base')
        feedback = dict(marks=[mark], changes=[legacy])
        workspace._bind_legacy_self_choices(feedback, resolve)
        edit = legacy['self_edit']
        self.assertEqual(edit, resolve(edit, mark))
        edits = core.confirmed_edits(text, [legacy])
        body = core.apply_edits(text, edits)
        self.assertEqual(body, '逐字保留资料名称。')
        plan = core.self_edit_readback_plan(text, [legacy], edits)
        place, = core.edit_readback(body, {'c': ('核对', body)}, plan)
        self.assertTrue(place['landed'])
        self.assertEqual(place['instruction']['quote'], '资料名称')
        ambiguous = text + text
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_anchor_changed'):
            core.plan_self_edit(ambiguous, {'c': core.edit_scope('核对', [(0, len(ambiguous))])},
                                dict(before='出处', self_text='资料名称'), mark, 'base')

    def _writing_revision_readback(self, original, sections, choice):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_workspace_service as workspace, authoring_workspace_writing as writing

        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        form, shape = writing.prepare_form(form, {'sections': sections})
        mark = dict(mark_id='m', run_id='run', unit_id=None, unit_digest='result')
        scopes = writing.self_edit_scopes({}, shape, original, mark['unit_id'])
        if choice.get('operation') == 'replace':
            target = choice['target']
            anchor, = core.self_edit_anchors(original, target, scopes[target])
            choice = dict(choice, anchor_id=anchor)
        edit = core.plan_self_edit(original, scopes, choice, mark, 'base')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(original, changes)
        amended = core.apply_edits(original, edits)
        revised, revised_shape = writing.revise_form(form, shape, amended, edits, [], feedback={'changes': changes})
        with patch.object(workspace, '_exact_source', return_value=(form, {})):
            plan = workspace._revision_readback_plan(None, {'feedback': {'run': {'changes': changes}}},
                writing, {'run_id': 'run', 'shape': shape}, user_id='user', is_admin=False, revised_shape=revised_shape)
        version = dict(skill_config_json={'writing_section_requirements': revised.writing_section_requirements},
                       output_schema_json={'author_shape': revised.author_shape.model_dump()})
        return writing, revised, version, plan

    def test_writing_readback_lands_second_section_requirement_after_first_section_example(self):
        first, second = '## 输出示例\n这里是合成内容。', '记录来源。'
        writing, revised, version, plan = self._writing_revision_readback(first + '\n' + second, [
            dict(key='one', title='第一章', source_quotes=[first]),
            dict(key='two', title='第二章', source_quotes=[second]),
        ], dict(operation='replace', target='two', before=second, self_text='保留出处。'))
        self.assertEqual(revised.writing_section_requirements['two'], '保留出处。')
        place, = core.edit_readback(revised.authoring_entry.original_text,
                                    writing.self_edit_instructions(None, version, {'two'}), plan)
        self.assertTrue(place['landed'], place)

    def test_writing_readback_rejects_second_section_instruction_with_only_an_example(self):
        first, second = '## 输出示例\n这里是合成内容。', '记录来源。'
        writing, revised, version, plan = self._writing_revision_readback(first + '\n' + second, [
            dict(key='one', title='第一章', source_quotes=[first]),
            dict(key='two', title='第二章', source_quotes=[second]),
        ], dict(operation='replace', target='two', before=second, self_text='保留出处。'))
        version['skill_config_json']['writing_section_requirements'] = dict(
            revised.writing_section_requirements, two='## 输出示例\n保留出处。')
        place, = core.edit_readback(revised.authoring_entry.original_text,
                                    writing.self_edit_instructions(None, version, {'two'}), plan)
        self.assertIsNotNone(place['body'])
        self.assertIsNone(place['instruction'])
        self.assertFalse(place['landed'], place)

    def test_legacy_quote_requires_reselection_when_one_section_has_multiple_matches(self):
        from app.services import authoring_workspace_service as workspace, authoring_workspace_writing as writing

        first, second = '保留出处并补充出处。', '核对出处。'
        original = first + '\n' + second
        shape = {'sections': [dict(key='one', title='第一节', source_quotes=[first]),
                              dict(key='two', title='第二节', source_quotes=[second])]}
        scopes = writing.self_edit_scopes({}, shape, original, None)
        mark = dict(mark_id='m', run_id='run', unit_id=None, unit_digest='result')
        feedback = dict(marks=[mark], changes=[dict(mark_id='m', choice='self', self_before='出处',
                                                   self_text='资料名称')])

        def resolve(choice, mark):
            return core.plan_self_edit(original, scopes, choice, mark, 'base')

        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_anchor_changed') as caught:
            workspace._bind_legacy_self_choices(feedback, resolve)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(resolve(dict(target='two', before='出处', self_text='资料名称'), mark)['target'], 'two')

    def test_writing_readback_lands_legacy_partial_edit_inside_section_quote(self):
        writing, revised, version, plan = self._writing_revision_readback('入院摘要请写明入院经过。', [
            dict(key='admission', title='入院摘要', source_quotes=['写明入院经过。']),
        ], dict(before='入院经过', self_text='入院原因'))
        self.assertEqual(revised.authoring_entry.original_text, '入院摘要请写明入院原因。')
        self.assertEqual(revised.writing_section_requirements['admission'], '写明入院原因。')
        place, = core.edit_readback(revised.authoring_entry.original_text,
                                    writing.self_edit_instructions(None, version, {'admission'}), plan)
        self.assertTrue(place['landed'], place)
        self.assertEqual(place['instruction']['context_before'], '写明')

    def test_target_version_and_material_are_checked_at_preview_boundary(self):
        for input_key in ('scope', 'value'):
            with self.subTest(input_key=input_key):
                original = ' \r\n😀逐字保留。\n '
                v1 = dict(skill_id='skill', skill_version_id='v1', logic_notes=original,
                    input_schema={'fields': [{'key': input_key, 'required': True}]})
                self.assertEqual(replay_target(self, run_id='run', skill_id='skill', original_version=v1,
                    next_version_id='v2', material={input_key: {'test': 1}},
                    parts=[('one', '第一处', ['a']), ('two', '第二处', [])], author_text=original,
                    before='逐字保留。', after='逐字保留。另列一项。'), (2, 1))

    def test_changes_are_located_on_same_original_and_overlap_is_rejected(self):
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edits_overlap'):
            core.confirmed_text('一二三四', [
                dict(mark_id='a', choice='apply', before='一二', after='改'),
                dict(mark_id='b', choice='self', self_before='二三', self_text='手改')])
        self.assertEqual(core.confirmed_text('保留', [dict(choice='skip')]), '保留')
        change, = core.merge_changes('重重', [{'mark_id': 'm'}], [dict(mark_id='m', before='重', after='新')])
        self.assertEqual(change['diagnosis_issue'], 'span_invalid')
        self.assertNotIn('before', change)

    def test_diagnosis_keeps_valid_suggestion_and_explains_each_rejection(self):
        text = '甲。乙。丙。'
        first, second, third = core.sentence_anchors(text)
        marks = [dict(mark_id=key) for key in ('good', 'missing', 'stale', 'empty', 'same', 'multiple', 'unmatched')]
        def edit(mark_id, sentence_id, replacement):
            return dict(mark_id=mark_id, sentence_id=sentence_id, replacement=replacement, disposition='edit')
        valid = edit('good', first, '改甲。')
        changes = core.merge_changes(text, marks, [valid, valid, edit('good', 'stale', '其他。'),
            edit('missing', None, '改。'), edit('stale', 'stale', '改。'), edit('empty', second, ' '),
            edit('same', second, '乙。'), edit('multiple', second, '改乙。'), edit('multiple', third, '改丙。')])
        self.assertEqual((changes[0]['before'], changes[0]['after']), ('甲。', '改甲。'))
        self.assertEqual([change['diagnosis_issue'] for change in changes[1:]],
            ['sentence_missing', 'sentence_unknown', 'replacement_invalid', 'replacement_unchanged',
             'mark_conflict', 'mark_unmatched'])
        for change in changes[1:]:
            self.assertNotIn('before', change)
            self.assertIn('填写自己的改法', change['evidence'])

    def test_sentence_anchors_preserve_utf16_whitespace_and_decimals(self):
        text = '😀 1.2；留在同句。\r\n 原样？再保留！\n重复。重复。'
        anchors = core.sentence_anchors(text)
        self.assertEqual(list(anchors.values()), [
            ('😀 1.2；留在同句。', 0, 12), (' 原样？', 14, 18), ('再保留！', 18, 22)])
        self.assertEqual(list(anchors), list(core.sentence_anchors(text)))
        self.assertFalse(set(anchors) & core.sentence_anchors(text + '新。').keys())

    def test_numbered_suggestions_respect_batch_overlap_and_section_boundaries(self):
        from app.services.authoring_workspace_writing import validate_edit_span

        text = '甲乙。丙丁。戊己。'
        first, second, third = core.sentence_anchors(text)
        suggestions = [dict(mark_id=mark, sentence_id=sentence, replacement='改。',
                            disposition='edit') for mark, sentence in [
            ('a', first), ('b', second), ('c', second), ('d', third), ('e', 'unknown'),
        ]]
        marks = [{'mark_id': s['mark_id']} for s in suggestions]
        shape = dict(sections=[dict(source_quotes=['乙。', '戊己。'])])
        validator = lambda original, start, end: validate_edit_span(original, shape, start, end)
        changes = core.merge_changes(text, marks, suggestions, validate_edit_span=validator)
        self.assertEqual([c.get('before') for c in changes], [None, None, None, '戊己。', None])
        self.assertTrue(all(c.get('evidence') for c in changes if not c.get('before')))
        for old in (
            [dict(choice=None, before='甲乙。', after='先改')],
            [dict(choice='self', self_before='甲乙。', self_text='先改')],
        ):
            changes = core.merge_changes(text, marks[:2], suggestions[:2], old=old)
            self.assertEqual([c.get('before') for c in changes], [None, '丙丁。'])
        skipped = [dict(choice='skip', before='甲乙。', after='先改')]
        self.assertEqual(core.merge_changes(text, marks[:1], suggestions[:1], old=skipped)[0]['before'], '甲乙。')

    def test_writing_comparison_keeps_insert_and_neighbour_in_own_sections(self):
        from app.services.authoring_workspace_writing import compare_results

        before = core.result_units('before', [('s:0', '保持原文', ['same']), ('s:1', '原段', ['same']),
                                             ('n:0', '邻段', ['same'])])
        after = core.result_units('after', [('s:0', '新增段', ['same']), ('s:1', '保持原文', ['same']),
                                           ('s:2', '更改后', ['same']), ('n:0', '邻段', ['same'])])
        self.assertEqual(compare_results(before, after), [
            {'key': 's', 'rows': [dict(before=[], after=['s:0'], changed=True),
                                  dict(before=['s:0'], after=['s:1'], changed=False),
                                  dict(before=['s:1'], after=['s:2'], changed=True)]},
            {'key': 'n', 'rows': [dict(before=['n:0'], after=['n:0'], changed=False)]},
        ])

    def test_writing_comparison_keeps_reason_and_only_host_attached_citations(self):
        from app.services.authoring_workspace_writing import compare_results, project_result

        refs = {'B1': {'quote': '资料原句'}, 'R2': {'quote': '病历原句'}}
        unchecked = '维生素 B1。【出处：R2】'
        first = dict(text='其他段确实有依据。【出处：B1】', source_ids=['B1'])
        second = dict(text=unchecked, reason='本句原文未核实')
        third = dict(text='宿主已核出处。【出处：R2】', source_ids=['R2'])

        def view(part):
            return dict(refs=refs, sections=[dict(key='section_1', reader_parts=[
                first, {'text': '\n\n'}, part, {'text': ' '}, third])])

        before = project_result('before', view(second))
        after = project_result('after', view({'text': unchecked}))
        self.assertEqual(before[0]['source_ids'], ['B1'])
        self.assertEqual(before[1]['source_ids'], ['R2'])
        self.assertEqual(before[1]['reader_parts'][0], {'text': '维生素 B1。（出处未核实）', 'reason': '本句原文未核实'})
        self.assertEqual(before[1]['reader_parts'][-1]['source_ids'], ['R2'])
        self.assertEqual(before[1]['text'], after[1]['text'])
        self.assertEqual([row['changed'] for row in compare_results(before, after)[0]['rows']], [False, True])
        historical = project_result('historical', dict(refs=refs, sections=[dict(key='s', text=unchecked)]))
        self.assertEqual(historical[0]['source_ids'], [])

    def test_switch_from_custom_pair_back_to_proposal_applies_proposal_pair(self):
        from app.services.authoring_workspace_service import _set_choices

        feedback = {'changes': [dict(mark_id='mark', before='甲', after='建议')]}
        _set_choices(feedback, [dict(mark_id='mark', choice='self', before='乙', self_text='手改')])
        self.assertEqual(core.confirmed_text('甲乙', feedback['changes']), '甲手改')
        _set_choices(feedback, [dict(mark_id='mark', choice='apply')])
        self.assertEqual(core.confirmed_text('甲乙', feedback['changes']), '建议乙')
        self.assertEqual(feedback['changes'][0]['self_before'], '乙')

    def test_final_edit_rechecks_run_unit_and_digest_and_reopens_only_stale_marks(self):
        from app.services import authoring_workspace_service as workspace

        before = core.result_units('run', [('s', '原来', []), ('t', '不变', [])])
        after = core.result_units('run', [('s', '后来', []), ('t', '不变', [])])
        first, second = [dict(mark_id=unit['unit_id'], run_id='run', unit_id=unit['unit_id'],
                              unit_digest=unit['unit_digest'], text='请核对') for unit in before]
        feedback = dict(marks=[first, second], base_version_id='v1', changes=[
            dict(mark_id='s', before='甲', after='一', choice='apply'),
            dict(mark_id='t', before='乙', after='二', choice='apply')])
        attempt = dict(run_id='run', version_id='v1')
        ws = dict(feedback={'run': feedback})
        ctx = dict(user_id='member', is_admin=False)
        with patch.object(workspace, 'fetch_one'), patch.object(workspace, '_feedback_context',
                                                                 return_value=(attempt, {}, after)):
            for stale in (first, dict(first, run_id='other'), dict(first, unit_id='gone')):
                feedback['marks'] = [stale, second]
                with self.assertRaises(AuthoringFormError) as rejected:
                    workspace._revision_source(object(), ws, None, attempt, **ctx)
                self.assertEqual(rejected.exception.detail, dict(code='workspace_result_changed', mark_ids=['s']))
            stale = workspace._stale_feedback('run', after, feedback)
            workspace._save_marks('run', after, feedback, [dict(first, unit_digest=after[0]['unit_digest'])], stale)
            self.assertEqual(feedback['changes'], [dict(mark_id='t', before='乙', after='二', choice='apply')])
            feedback['changes'].append(dict(mark_id='s', before='甲', after='三', choice='apply'))
            ready = workspace._current_revision_feedback(object(), ws, None, attempt, **ctx)
            self.assertEqual(core.confirmed_text('甲乙', ready['changes']), '三二')


class WholeResultDiagnosisTests(unittest.TestCase):
    """A mark on the whole result gets a usable edit: the model sees the result, ids stay internal,
    and an adapter's own spans are separate anchors (walkthrough 11-30 F4)."""

    def test_whole_result_mark_sends_result_and_edit_lands_inside_section_quote(self):
        from app.services import authoring_trial_diagnose_service as diagnosis
        from app.services import authoring_workspace_writing as writing

        text = '根据一份材料写一段：列出每一项的名称和数量，每项一行；没写清楚的地方标出来。'
        quote = '列出每一项的名称和数量，每项一行'
        shape = {'sections': [{'key': 's1', 'title': '清单', 'source_quotes': [quote]}]}
        cuts = writing.edit_cuts(text, shape)
        units = [dict(unit_id='u1', text='第一项 2 个'), dict(unit_id='u2', text='第二项 1 个')]
        mark = dict(mark_id='mark', unit_id=None, text='只列最终确定的项目。')
        seen = {}

        def fake_call(conn, model, context, **kwargs):
            seen.update(context)
            sentence = next(item['sentence_id'] for item in context['author_sentences'] if item['text'] == quote)
            return dict(suggestions=[dict(mark_id='M1', disposition='edit', sentence_id=sentence,
                replacement=quote + '，只列最终确定的项目', evidence='标记 M1 指出范围过宽，应改 S2。')]), None

        with patch.object(diagnosis, '_trial_row', return_value={}), \
                patch('app.services.authoring_assist_service._call', side_effect=fake_call):
            suggestions = diagnosis.diagnose_workspace(object(), user_id='u', is_admin=False, run_id='run',
                original_text=text, marks=[mark], units=units, authorized_digest={}, cuts=cuts)
        self.assertIn('第一项 2 个', seen['result'])
        self.assertIn('第二项 1 个', seen['result'])
        self.assertNotIn('M1', suggestions[0]['evidence'])
        self.assertNotIn('S2', suggestions[0]['evidence'])
        change, = core.merge_changes(text, [mark], suggestions, cuts=cuts,
            validate_edit_span=lambda original, start, end: writing.validate_edit_span(original, shape, start, end))
        self.assertNotIn('diagnosis_issue', change)
        self.assertEqual(change['before'], quote)
        # Without the adapter's cuts the same suggestion straddles the quote and is refused.
        whole = next(iter(core.sentence_anchors(text)))
        refused, = core.merge_changes(text, [mark], [dict(mark_id='mark', disposition='edit', sentence_id=whole,
            replacement=text + '补一句。')],
            validate_edit_span=lambda original, start, end: writing.validate_edit_span(original, shape, start, end))
        self.assertEqual(refused['diagnosis_issue'], 'span_invalid')
        self.assertNotIn('模型', refused['evidence'])
